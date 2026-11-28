"""Download Public Report's local female voices without API credentials."""

import argparse
import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

from huggingface_hub import hf_hub_download

from speech import PIPER_VOICES, RASA_MODEL, prepare_prompts


VOICE_REPO = "rhasspy/piper-voices"
PIPER_SOURCES = {
    "te": ("5ec43b186ef915a195d3ddbcfd9916e76c503c3f", "te/te_IN/padmavathi/medium"),
    "en": ("5ec43b186ef915a195d3ddbcfd9916e76c503c3f", "en/en_US/lessac/medium"),
    "hi": ("a60bfb1358818a92675b3a2d9d48fb8ea47035c1", "hi/hi_IN/priyamvada/medium"),
}
RASA_RELEASE = "https://github.com/h2210316651/indic-tts/releases/download/v1.0.0"
RASA_FILES = {
    RASA_MODEL: "130d2c74c8e144f687b0e1e5179af07640393285d9611d404d613fe468cd3ae6",
    "vocab.json": "585c5f327a783f4ecc7723487f2d04dc19f0a6d31d9702d6068f9abe434a37f9",
}


def download_rasa(destination):
    for name, expected in RASA_FILES.items():
        target = destination / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        temporary = target.with_suffix(target.suffix + ".partial")
        try:
            sha = hashlib.sha256()
            with urlopen(f"{RASA_RELEASE}/{name}", timeout=90) as source, temporary.open("wb") as output:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    sha.update(block)
                    output.write(block)
            if sha.hexdigest() != expected:
                raise ValueError(f"Voice asset checksum failed for {name}")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path, nargs="?", default=Path("models/voice"))
    parser.add_argument("--prompts", type=Path)
    arguments = parser.parse_args()
    destination = arguments.destination
    destination.mkdir(parents=True, exist_ok=True)
    for locale, filename in PIPER_VOICES.items():
        revision, folder = PIPER_SOURCES[locale]
        for asset in (filename, filename + ".json"):
            target = destination / asset
            if target.is_file():
                continue
            downloaded = Path(hf_hub_download(
                VOICE_REPO, asset, subfolder=folder, revision=revision, local_dir=destination,
            ))
            downloaded.replace(target)
    download_rasa(destination)
    if arguments.prompts:
        os.environ["PUBLIC_REPORT_NEURAL_VOICES"] = str(destination)
        os.environ["PUBLIC_REPORT_TELUGU_VOICE"] = str(destination)
        prepare_prompts(arguments.prompts)
