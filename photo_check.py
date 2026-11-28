"""Check whether a submission photo visibly matches a pothole report."""

import io
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from onnxruntime import InferenceSession, SessionOptions
from PIL import Image, ImageOps
from tokenizers import Tokenizer


MODEL_FILES = (
    "tokenizer.json",
    "onnx/text_model_quantized.onnx",
    "onnx/vision_model_quantized.onnx",
)
MODEL_DIRECTORY = Path(os.environ.get("PUBLIC_REPORT_PHOTO_MODEL", "models/photo"))
POSITIVE = (
    "a close-up photograph of a pothole in an asphalt road",
    "a deep pothole with broken edges in a paved street",
    "several potholes in a damaged asphalt road",
    "large holes in the pitted asphalt pavement of a residential road",
    "an outdoor photograph of craters and broken patches in a road surface",
    "a water-filled pothole with visible broken pavement around it",
)
NEGATIVE = (
    "a street light or light pole photographed against the sky",
    "a portrait or selfie of a person",
    "an indoor scene, furniture, or a room",
    "a building facade or a storefront",
    "a car, bike, or parked vehicle",
    "an ordinary paved street with no potholes",
    "a puddle of rainwater on an otherwise smooth road",
    "a manhole cover or a storm drain on a road",
    "rubbish and garbage beside a street",
    "cracks on the surface of an asphalt road with no holes",
)
_init_lock = Lock()


class PhotoCheckUnavailable(RuntimeError):
    """The local image model could not run."""


def configured():
    return all((MODEL_DIRECTORY / filename).is_file() for filename in MODEL_FILES)


def _unit(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-8)


def _session(path):
    options = SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _model():
    tokenizer = Tokenizer.from_file(str(MODEL_DIRECTORY / MODEL_FILES[0]))
    tokenizer.enable_truncation(max_length=77)
    tokenizer.enable_padding(pad_id=49407, pad_token="<|endoftext|>")
    encoded = tokenizer.encode_batch(list(POSITIVE + NEGATIVE))
    text = _session(MODEL_DIRECTORY / MODEL_FILES[1])
    features = {
        "input_ids": np.array([item.ids for item in encoded], dtype=np.int64),
        "attention_mask": np.array([item.attention_mask for item in encoded], dtype=np.int64),
    }
    prompts = text.run(["text_embeds"], {item.name: features[item.name] for item in text.get_inputs()})[0]
    return _session(MODEL_DIRECTORY / MODEL_FILES[2]), _unit(prompts)


def _views(photo):
    try:
        with Image.open(io.BytesIO(photo)) as source:
            if source.format != "JPEG" or min(source.size) < 96 or source.width * source.height > 12_000_000:
                raise ValueError("expected a suitably sized JPEG")
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("invalid JPEG") from error
    width, height = image.size
    size = (224, 224)
    method = Image.Resampling.BICUBIC
    # A center crop can lose damage at the edge of a wide road photo.
    views = [
        ImageOps.fit(image, size, method=method),
        image.resize(size, method),
        ImageOps.fit(image.crop((0, int(height * .24), width, height)), size, method=method, centering=(.5, .75)),
        ImageOps.fit(image.crop((0, int(height * .20), int(width * .75), height)), size, method=method, centering=(.45, .7)),
        ImageOps.fit(image.crop((int(width * .25), int(height * .20), width, height)), size, method=method, centering=(.55, .7)),
    ]
    mean = np.array([.48145466, .4578275, .40821073], dtype=np.float32)
    deviation = np.array([.26862954, .26130258, .27577711], dtype=np.float32)
    stack = np.stack([np.asarray(view, dtype=np.float32) for view in views]) / 255
    return np.ascontiguousarray(((stack - mean) / deviation).transpose(0, 3, 1, 2))


def photo_scores(photo):
    pixels = _views(photo)
    if not configured():
        raise PhotoCheckUnavailable("photo model files are missing")
    try:
        with _init_lock:
            vision, prompts = _model()
        image = _unit(vision.run(["image_embeds"], {"pixel_values": pixels})[0])
        return image @ prompts.T
    except Exception as error:
        raise PhotoCheckUnavailable("photo model inference failed") from error


@lru_cache(maxsize=12)
def check_photo(photo):
    scores = photo_scores(photo)
    positive = np.max(scores[:, :len(POSITIVE)], axis=1)
    alternatives = scores[:, len(POSITIVE):]
    negative = np.max(alternatives, axis=1)
    unrelated = np.max(alternatives[:2, :5], axis=1)
    margin = positive - negative
    if np.any((unrelated >= .217) & (unrelated - positive[:2] >= .011)):
        return "mismatch"
    if np.any((positive[:2] >= .24) & (margin[:2] >= .020)):
        return "match"
    # Require two agreeing road crops for an otherwise ambiguous whole image.
    crop_matches = (positive[2:] >= .295) & (margin[2:] >= .007)
    if np.count_nonzero(crop_matches) >= 2 and np.max(positive[2:]) >= .305:
        return "match"
    if np.all((negative[:2] >= .24) & (margin[:2] <= -.025)):
        return "mismatch"
    return "uncertain"
