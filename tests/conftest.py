import subprocess

import pytest

from openshorts.transcript import Transcript, Word


def speech(text: str, start: float = 0.0, pace: float = 0.3, gap: float = 0.4) -> list[Word]:
    """Words at an even pace, with a short gap after every sentence."""
    words, clock = [], start
    for token in text.split():
        words.append(Word(f" {token}", round(clock, 3), round(clock + pace * 0.9, 3)))
        clock += pace + (gap if token[-1] in ".?!" else 0)
    return words


@pytest.fixture
def transcript() -> Transcript:
    return Transcript("en", speech("This is a short test. It has two sentences and then it ends here."))


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    """Six seconds: a flash of white and a click at exactly 3.0 seconds, so picture and sound can be compared."""
    path = tmp_path_factory.mktemp("media") / "source.mp4"
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x203040:s=640x360:r=30:d=6",
            "-f", "lavfi", "-i", "aevalsrc='0.8*sin(2*PI*1000*t)*between(t,3,3.1)':s=48000:d=6",
            "-vf", "drawbox=c=white:t=fill:enable='between(t,3,3.099)'",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path
