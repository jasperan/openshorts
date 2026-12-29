"""The `openshorts` command."""

import argparse
import json
import logging
import re
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from . import __version__, captions, doctor, ingest, media, moments, reframe
from .config import PACKAGE_DIR
from .dub import TARGETS, VOICES_GENDER, Dubber
from .llm import LLMUnavailable
from .moments import LANGUAGES
from .pipeline import Options, edit_for, make_clip
from .transcript import transcribe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="openshorts", description="Turn a long video into finished vertical clips on your own machine."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", metavar="command", required=True)
    _clip_arguments(commands.add_parser("clip", help="make clips from a video file or a link"))
    serve = commands.add_parser("serve", help="open the studio in your browser")
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this machine only)")
    serve.add_argument("--port", type=int, default=5175)
    serve.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    commands.add_parser("doctor", help="check what is installed and what will be used")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return {"clip": _clip, "serve": _serve, "doctor": _doctor}[args.command](args)
    except (media.MediaError, LLMUnavailable) as error:
        print(f"\nerror: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130


def _clip_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("video", help="a video file or a link")
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("clips"), help="folder for the clips (default: ./clips)"
    )
    parser.add_argument("-n", "--count", type=_count, default=0, help="how many clips (default: depends on the length)")
    parser.add_argument("--min", type=_seconds, default=15, metavar="SECONDS", help="shortest clip (default: 15)")
    parser.add_argument("--max", type=_seconds, default=60, metavar="SECONDS", help="longest clip (default: 60)")
    parser.add_argument("--topic", default="", help="only pick moments about this")
    parser.add_argument(
        "--language", choices=sorted(LANGUAGES), metavar="LANGUAGE", default="",
        help="spoken language, such as en or es (default: detect)",
    )  # fmt: skip
    parser.add_argument("--layout", choices=reframe.LAYOUTS, default="auto", help="default: auto")
    parser.add_argument(
        "--style", choices=captions.STYLE_NAMES, default="marker", help="caption style (default: marker)"
    )
    parser.add_argument("--no-hook", action="store_true", help="no opening line on screen")
    parser.add_argument("--keep-pauses", action="store_true", help="do not cut long silences")
    parser.add_argument("--no-llm", action="store_true", help="pick moments by rules, without Ollama")
    parser.add_argument(
        "--dub", choices=sorted(TARGETS), metavar="LANGUAGE", help="speak the clips in another language, such as es"
    )
    parser.add_argument("--voice", choices=VOICES_GENDER, default="female", help="voice for --dub (default: female)")
    parser.add_argument("--list", action="store_true", help="print the chosen moments and stop before rendering")
    parser.add_argument("--json", action="store_true", help="print the result as JSON on standard output")


def _seconds(text: str) -> float:
    value = float(text)
    if not 1 <= value <= 600:
        raise argparse.ArgumentTypeError("use a number of seconds from 1 to 600")
    return value


def _count(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 30:
        raise argparse.ArgumentTypeError("use a number from 1 to 30")
    return value


def _clip(args: argparse.Namespace) -> int:
    if args.min >= args.max:
        raise media.MediaError("--min must be smaller than --max")
    if args.output.exists() and not args.output.is_dir():
        raise media.MediaError(f"{args.output} is a file. Choose a folder with -o")
    media.require_ffmpeg()
    began = time.monotonic()
    options = Options(
        args.count, args.min, args.max, args.topic, args.language, args.layout, args.style,
        not args.no_hook, args.keep_pauses, not args.no_llm,
    )  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="openshorts_") as scratch:
        if "://" in args.video:
            with _Bar("Downloading") as bar:
                source, title = ingest.download(args.video, Path(scratch), bar)
        else:
            source = Path(args.video).expanduser()
            title = source.stem
            if not source.is_file():
                raise media.MediaError(f"There is no file at {source}")
        info = media.probe(source)
        if not info.has_audio:
            raise media.MediaError("This video has no sound. OpenShorts picks clips from what is said.")
        with _Bar("Transcribing") as bar:
            transcript = transcribe(source, info.duration, args.language or None, bar, bar.note)
        with _Bar("Choosing moments") as bar:
            found = moments.find(
                transcript, info.duration, count=options.count, min_length=options.min_length,
                max_length=options.max_length, topic=options.topic, use_llm=options.use_llm, progress=bar, notify=bar.note,
            )  # fmt: skip
        if not found:
            raise media.MediaError("No passage fits. Is there speech in the video? Try a smaller --min or no --topic.")

        results = []
        if not args.list:
            args.output.mkdir(parents=True, exist_ok=True)
        for number, moment in enumerate(found, 1):
            result = asdict(moment)
            _say(f"\n{number}. {moment.title}")
            _say(f"   {_clock(moment.start)} to {_clock(moment.end)}. {moment.reason}")
            if not args.list:
                name = f"{number:02d}-{_slug(moment.title or title)}"
                dubber = Dubber(args.dub, args.voice) if args.dub else None
                with _Bar("   Rendering") as bar:
                    length = make_clip(
                        source, info, transcript, edit_for(moment.start, moment.end, moment.hook, options),
                        args.output, name, dubber=dubber, progress=bar,
                    )  # fmt: skip
                path = args.output / f"{name}.mp4"
                result |= {"file": str(path), "length": round(length, 2)}
                _say(f"   {path}  {length:.0f}s")
            results.append(result)
    summary = json.dumps(
        {"title": title, "language": transcript.language, "clips": results}, ensure_ascii=False, indent=2
    )
    if not args.list:
        (args.output / "clips.json").write_text(summary + "\n", encoding="utf-8")
    if args.json:
        print(summary)
    elif not args.list:
        _say(
            f"\n{len(results)} clip{'s' * (len(results) != 1)} in {args.output}/ after {_clock(time.monotonic() - began)}"
        )
    return 0


def _serve(args: argparse.Namespace) -> int:
    import threading
    import webbrowser

    import uvicorn

    address = f"http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0', '::') else args.host}:{args.port}"
    marks, usable = doctor.lines()
    _print_checks(marks)
    if not usable:
        return 1
    if not (PACKAGE_DIR / "web" / "index.html").exists():
        raise media.MediaError(
            "The web app is not built. Run: npm --prefix dashboard ci && npm --prefix dashboard run build"
        )
    _say(f"\nOpenShorts is at {address}  (Ctrl-C stops it)")
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [address]).start()
    uvicorn.run("openshorts.server:app", host=args.host, port=args.port, log_level="warning")
    return 0


def _doctor(_: argparse.Namespace) -> int:
    marks, usable = doctor.lines()
    _print_checks(marks)
    return 0 if usable else 1


def _print_checks(marks: list[tuple[str, str, str]]) -> None:
    for mark, name, detail in marks:
        print(f"[{mark}] {name:<14} {detail}")


class _Bar:
    """A progress line on a terminal, one plain line when the output is piped."""

    def __init__(self, label: str):
        self.label, self.live, self.shown = label, sys.stderr.isatty(), -1

    def __call__(self, fraction: float) -> None:
        percent = int(100 * min(1.0, fraction))
        if self.live and percent != self.shown:
            self.shown = percent
            print(f"\r\033[K{self.label} {'━' * (percent // 4):<25} {percent}%", end="", file=sys.stderr, flush=True)

    def note(self, text: str) -> None:
        _say(f"{chr(13)}{chr(27)}[K{text}" if self.live else text)
        self.shown = -1

    def __enter__(self) -> "_Bar":
        self.began = time.monotonic()
        self(0.0)
        return self

    def __exit__(self, error, *_) -> None:
        if self.live:
            print("\r\033[K", end="", file=sys.stderr)
        if error is None:
            _say(f"{self.label} done in {_clock(time.monotonic() - self.began)}")


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def _slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text.lower(), flags=re.UNICODE).strip("-_")[:50].rstrip("-") or "clip"
