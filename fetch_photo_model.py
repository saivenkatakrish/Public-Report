"""Download the pinned public image model used for the pothole photo check."""

import argparse
from pathlib import Path

from huggingface_hub import snapshot_download


PHOTO_MODEL = "Xenova/clip-vit-base-patch32"
PHOTO_REVISION = "4c1807b705b1d015fb032789cc4d221b23025a6f"
PHOTO_FILES = (
    "tokenizer.json",
    "onnx/text_model_quantized.onnx",
    "onnx/vision_model_quantized.onnx",
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path, nargs="?", default=Path("models/photo"))
    target = parser.parse_args().destination
    snapshot_download(PHOTO_MODEL, revision=PHOTO_REVISION, local_dir=target, allow_patterns=PHOTO_FILES)
    print(f"Photo model ready in {target.resolve()}")
