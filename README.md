<h1><img src="dashboard/public/logo.svg" height="28" alt=""> OpenShorts</h1>

Turns a long video into vertical clips with captions, on your own computer. It finds the good parts, keeps whoever is speaking in the frame, and lets you edit each clip by its transcript. No account, no key, no watermark.

![Left: the original video with the part OpenShorts shows marked in red. Right: the finished clip. The frame moves to the guest when he starts to answer, then two people share a split screen.](docs/demo.webp)

<sub>Left, the original with the chosen frame in red. Right, the finished clip. Footage: NASA (public domain) and <a href="https://commons.wikimedia.org/wiki/File:Technoculture-on-EuroScientist_-9_Sabina_Lonelli.webm">Federica Bressan</a> (CC BY 3.0).</sub>

## Start

With Docker:

```bash
git clone https://github.com/jasperan/openshorts.git
cd openshorts
docker compose up --build
```

Open <http://localhost:5175> and drop in a video.

Without Docker you need [FFmpeg](https://ffmpeg.org/download.html), [uv](https://docs.astral.sh/uv/) and Node.js 20 or newer:

```bash
git clone https://github.com/jasperan/openshorts.git
cd openshorts
npm --prefix dashboard ci && npm --prefix dashboard run build
uv run openshorts serve
```

To choose moments by meaning, OpenShorts asks a small language model in [Ollama](https://ollama.com):

```bash
ollama pull qwen3.5:4b
```

Without Ollama it still works and picks moments by rules: questions, strong openings, finished sentences. `uv run openshorts doctor` tells you what it found.

<details>
<summary>NVIDIA GPU, or Ollama in a container</summary>

An NVIDIA GPU makes transcription much faster and allows a better Whisper model:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build   # Docker
uv run --extra gpu openshorts serve                                         # without Docker
```

The container looks for Ollama on your computer. On Linux, Ollama must listen on more than localhost for that (`OLLAMA_HOST=0.0.0.0`). Or run Ollama in a container too:

```bash
echo OPENSHORTS_OLLAMA_URL=http://ollama:11434 >> .env
docker compose --profile ollama up --build
```

</details>

## What it does

![The editor: clips on the left, the vertical preview in the middle, the transcript on the right.](docs/editor.webp)

- **Finds moments.** A local model reads the whole transcript and picks passages that open on a strong line and make sense alone. Each clip then runs to where the thought is finished, not to where the model stopped reading. You see why each was picked.
- **Follows the speaker.** A speaker detection network matches lips to sound, so the frame goes to the person talking and not to the biggest face. Two people share a split screen while they talk to each other. Calls are cut along their tiles, and name bars are cropped out where they can be found.
- **Edits like text.** Select words to trim the clip, cut a passage or correct a caption. Long pauses go by themselves. What you cut is skipped in the preview at once, while the file is made again.
- **Captions as you see them.** Five styles, shown live over the video. The file is 1080 × 1920, encoded once from the original, with loudness set for social apps.
- **Dubs.** Translates a clip into one of 30 languages with a new voice, timed sentence by sentence, with new captions.
- **Publishes, if you want.** With an [Upload-Post](https://upload-post.com) key it posts to TikTok, Instagram and YouTube. Without one, download the clip and copy the text.

| Marker | Beat | Clean | Serif | Plate |
|---|---|---|---|---|
| ![](docs/style-marker.webp) | ![](docs/style-beat.webp) | ![](docs/style-clean.webp) | ![](docs/style-serif.webp) | ![](docs/style-plate.webp) |

## From the terminal

```bash
uv run openshorts clip talk.mp4                               # clips in ./clips
uv run openshorts clip talk.mp4 -n 3 --topic "bridges" --style beat
uv run openshorts clip https://example.com/talk.mp4 --list    # only show the moments
uv run openshorts clip talk.mp4 --dub es --json
```

Each clip comes with a `.srt` file, and `clips.json` has the titles, descriptions and times. `uv run openshorts clip --help` lists every option. The web app's API is documented at `/api/docs` while it runs.

How long it takes depends on the machine. A 55-minute NASA podcast became 12 clips, six minutes of video, in 15 minutes: 7 to transcribe, 3 to choose, 5 to render. That was one run on 30 processor cores that were busy with other work. Whisper ran on the processor, the language model on an NVIDIA A10.

## What leaves your computer

Making clips sends nothing anywhere. These are all the exceptions:

| When you | Goes to |
|---|---|
| Run it the first time | Hugging Face, to download the Whisper model (0.5 GB, or 1.6 GB with a GPU) |
| Paste a link | The site you linked |
| Dub a clip | Microsoft, which gets the translated text and returns the voice. The translation itself is local |
| Publish | Upload-Post, which gets the clip and its text |
| Use AI Shorts or make a YouTube thumbnail | Google Gemini, fal.ai and ElevenLabs, with your keys |
| Set an S3 bucket in `.env` | Your bucket |

### Security

The server only answers on your own computer. It has no login, so do not open it to a network you do not trust. To reach it from another machine, put a proxy with a password in front and add its name to `OPENSHORTS_ALLOWED_HOSTS`. [`.env.example`](.env.example) lists all settings.

## Two extra tools

**AI Shorts** writes and renders a product video with an AI-generated presenter. It uses paid services and shows the estimated price first. **YouTube Studio** suggests titles from what is said, writes a description with chapters, and makes thumbnails with Gemini. Titles and descriptions use the local model.

Clips never need either one. Docker includes what they need; without it, start with `uv run --extra cloud openshorts serve`.

## Limits

- Moments are picked from the words. A great silent goal or a dance will be missed.
- The model is small. It sorts, it does not predict views. Read the title and description before you post them.
- Titles and logos drawn over the original picture can still be cut off at the sides.
- Faces turned fully away or very small in the frame cannot be followed. Set the framing to Whole or Split for those clips.
- Captions cover Latin, Greek and Cyrillic letters. Other scripts use a font from your system if it has one.
- Only clip videos you have the right to use.

## Develop

```bash
uv run openshorts serve --no-browser      # API on 5175
npm --prefix dashboard run dev            # web app on 5173, with reload
uv run ruff check . && uv run pytest
```

[CLAUDE.md](CLAUDE.md) explains how the code fits together. If you used version 2, the [changelog](CHANGELOG.md) says what moved, and which credentials to replace.

## Credits

OpenShorts is a fork of [mutonby/openshorts](https://github.com/mutonby/openshorts), which grew out of [Autocrop-vertical](https://github.com/kamilstanuch/Autocrop-vertical). It stands on [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [LR-ASD](https://github.com/Junhua-Liao/LR-ASD), [YuNet](https://github.com/opencv/opencv_zoo), [Ollama](https://ollama.com), [edge-tts](https://github.com/rany2/edge-tts), [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [FFmpeg](https://ffmpeg.org). [THIRD_PARTY.md](THIRD_PARTY.md) has the licenses.

MIT, see [LICENSE](LICENSE).
