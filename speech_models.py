import io
import json
import os
import re
import unicodedata
from contextvars import ContextVar
from pathlib import Path
from threading import Lock


LANGUAGES = {"en", "te", "hi", "kn", "ta", "mr", "bn"}
MODEL_PATH = os.environ.get("ROADREPORT_MODEL", "")
TELUGU_PATH = os.environ.get("ROADREPORT_TELUGU_MODEL", "")
LANGUAGE_PATH = os.environ.get("ROADREPORT_LANGUAGE_MODEL", "")
MIN_LANGUAGE_CONFIDENCE = 0.35
MIN_SCRIPT_CONFIDENCE = 0.18
SAMPLE_RATE = 16000
MAX_TRANSCRIPT_TOKENS = 360
SCRIPT_RANGES = {
    "te": ("\u0c00", "\u0c7f"),
    "kn": ("\u0c80", "\u0cff"),
    "ta": ("\u0b80", "\u0bff"),
    "hi": ("\u0900", "\u097f"),
    "mr": ("\u0900", "\u097f"),
    "bn": ("\u0980", "\u09ff"),
}
POTHOLE_TERMS = {
    "en": ("pothole", "pot hole"),
    "te": ("గుంత", "గుంట", "గోతు", "పాట్హోల్", "పోత్హోల్", "పాటుహోల్"),
    "hi": ("गड्ढ", "गढ्ढ", "गड्ड", "खड्ड"),
    "kn": ("ಗುಂಡಿ", "ಗುಂಡೀ", "ಹೊಂಡ", "ಹೋಂಡ"),
    "ta": ("பள்ளம்", "குழி"),
    "mr": ("खड्ड", "खड्ढ"),
    "bn": ("গর্ত", "গর্ৎ"),
}
_lock = Lock()
_recognizers = {}
_encoder_cache = ContextVar("whisper_encoder_cache", default=None)
_identifier = None
_labels = None
_marathi_words = re.compile(r"(?:^|\s)(?:आहे[तस]?|जवळ|रस्त्यावर|मध्ये|खड्डा|यांनी|सांगितले)(?:[\s.!?।]|$)")
_script_shifts = {"kn": ord("ಕ") - ord("क"), "bn": ord("ক") - ord("क")}


def configured():
    return bool(MODEL_PATH and (Path(MODEL_PATH) / "model.bin").is_file())


def recognizer(path):
    if path not in _recognizers:
        from faster_whisper import WhisperModel

        class WhisperModelWithCache(WhisperModel):
            def encode(self, features):
                cache = _encoder_cache.get()
                if cache is None:
                    return super().encode(features)
                key = (self, features.shape, features.dtype.str, features.tobytes())
                if key not in cache:
                    # Alternate languages can use identical features for the same recording.
                    cache[key] = super().encode(features)
                return cache[key]

        _recognizers[path] = WhisperModelWithCache(
            path,
            device="cpu",
            compute_type="int8",
            local_files_only=True,
            cpu_threads=min(4, os.cpu_count() or 1),
        )
    return _recognizers[path]


def rank_languages(audio, scores):
    # A clear language-ID result avoids a second model pass before transcription.
    if max(scores.values(), default=0) >= .90:
        return sorted(scores.items(), key=lambda candidate: candidate[1], reverse=True)
    _, _, whisper_scores = recognizer(MODEL_PATH).detect_language(audio=audio)
    for language, confidence in whisper_scores:
        if language in LANGUAGES:
            scores[language] = max(scores.get(language, 0), confidence)
    return sorted(scores.items(), key=lambda candidate: candidate[1], reverse=True)


def _load_language_identifier():
    global _identifier, _labels
    if _identifier is None:
        import onnxruntime as ort

        path = Path(LANGUAGE_PATH)
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(3, os.cpu_count() or 1)
        labels = json.loads((path / "lang_map.json").read_text(encoding="utf-8"))
        _identifier = ort.InferenceSession(
            str(path / "voxlingua107.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        _labels = labels
    return _identifier, _labels


def preload_transcription_models():
    """Load the configured recognizers and language identifier before serving audio."""
    if not configured():
        return
    with _lock:
        recognizer(MODEL_PATH)
        if LANGUAGE_PATH:
            _load_language_identifier()
        if TELUGU_PATH:
            recognizer(TELUGU_PATH)


def voxlingua_scores(audio):
    import numpy as np

    identifier, labels = _load_language_identifier()
    logits = identifier.run(["logits"], {"audio": audio[None, :]})[0][0]
    return [(labels[str(index)]["iso"], float(np.exp(score))) for index, score in enumerate(logits)]


def _prepare_audio(audio):
    import numpy as np

    if not SAMPLE_RATE * .3 <= audio.size <= 23 * SAMPLE_RATE:
        return None
    frame_size = 320
    complete_frames = audio.size // frame_size
    frames = audio[:complete_frames * frame_size].reshape(complete_frames, frame_size)
    levels = np.sqrt(np.mean(frames * frames, axis=1))
    threshold = max(.00035, min(.007, float(np.max(levels)) * .08))
    active = np.flatnonzero(levels >= threshold)
    if active.size < 6:
        return None
    start = max(0, int(active[0]) * frame_size - 4000)
    end = min(audio.size, (int(active[-1]) + 1) * frame_size + 5600)
    trimmed = audio[start:end]
    reference = max(float(np.percentile(np.abs(trimmed), 98)), .001)
    gain = max(1.0, min(30.0, .12 / reference))
    return np.clip(trimmed * gain, -1.0, 1.0)


def _matches_script(text, language):
    if language == "en":
        return sum(character.isascii() and character.isalpha() for character in text) >= 4
    lower, upper = SCRIPT_RANGES[language]
    return sum(lower <= character <= upper and character.isalpha() for character in text) >= 4


def _decode(audio, language, confirmation=False):
    specialist = language == "te" and bool(TELUGU_PATH)
    engine = recognizer(TELUGU_PATH if specialist else MODEL_PATH)
    token_limit = 72 if confirmation else MAX_TRANSCRIPT_TOKENS
    segments, _ = engine.transcribe(
        audio,
        language=language,
        beam_size=1 if confirmation else 2 if language == "en" else 3,
        temperature=0.0,
        without_timestamps=True,
        condition_on_previous_text=False,
        vad_filter=not specialist,
        vad_parameters={"min_silence_duration_ms": 1400, "speech_pad_ms": 400},
        max_new_tokens=token_limit,
    )
    parts = [segment for segment in segments if segment.text.strip()]
    text = " ".join(segment.text.strip() for segment in parts)
    complete = "\ufffd" not in text and all(
        len(segment.tokens) < token_limit - 2 and segment.compression_ratio < 2.6 for segment in parts
    )
    sounded = complete and any(
        segment.avg_logprob >= -1.05 and segment.no_speech_prob < .70 for segment in parts
    )
    return text, sounded


def _pothole_phrase(text, language):
    if not _matches_script(text, language):
        return False
    phrase = unicodedata.normalize("NFC", text.casefold())
    if language == "en":
        return bool(re.search(r"\bpot[ -]?holes?\b", phrase))
    compact = re.sub(r"[\s\u200c\u200d-]", "", phrase)
    return len(text.split()) >= 2 and any(term in compact for term in (*POTHOLE_TERMS[language], "pothole"))


def _restore_indic_script(text, language):
    shift = _script_shifts.get(language)
    if shift is None or _matches_script(text, language) or not _matches_script(text, "hi"):
        return text
    # The speech model sometimes writes these languages phonetically in Devanagari.
    characters = []
    for character in text:
        if "\u0900" <= character <= "\u097f":
            mapped = "ব" if language == "bn" and character == "व" else chr(ord(character) + shift)
            if unicodedata.category(mapped)[0] in "LMN":
                character = mapped
        characters.append(character)
    return "".join(characters)


def _auto_transcribe(audio):
    model_scores = voxlingua_scores(audio) if LANGUAGE_PATH else []
    scores = {language: confidence for language, confidence in model_scores if language in LANGUAGES}
    guess = max(scores, key=scores.get, default=None)
    decoded = {}
    # Hindi and Marathi share a script. Use the full ranking for those guesses.
    if guess not in {None, "hi", "mr"} and .80 <= scores[guess] < .90:
        text, sounded = decoded[guess] = _decode(audio, guess)
        if sounded and _pothole_phrase(text, guess):
            return {"text": text, "language": guess, "confidence": scores[guess]}

    ranked = rank_languages(audio, scores)
    if not ranked:
        return {"text": "", "language": None, "confidence": 0, "reason": "uncertain_language"}
    first, confidence = ranked[0]
    candidates = [language for language, score in ranked[:3] if score >= .045]
    if TELUGU_PATH and confidence < MIN_LANGUAGE_CONFIDENCE and "te" not in candidates:
        candidates = ["te", *candidates[:2]] if confidence < .24 else candidates[:2] + ["te"]
    scores = dict(ranked)
    for language in candidates:
        if language not in decoded:
            decoded[language] = _decode(audio, language)
        text, sounded = decoded[language]
        if scores[language] >= .8:
            text = _restore_indic_script(text, language)
        if language == "hi" and sounded and scores.get("mr", 0) >= .08 and _marathi_words.search(text):
            return {"text": text, "language": "mr", "confidence": scores["mr"]}
        decoded[language] = text, sounded
        if sounded and _pothole_phrase(text, language):
            return {"text": text, "language": language, "confidence": scores.get(language, 0)}
        if language == first and confidence >= .8 and sounded and _matches_script(text, language):
            return {"text": text, "language": language, "confidence": confidence}
    text, sounded = decoded.get(first, ("", False))
    if confidence >= MIN_LANGUAGE_CONFIDENCE and sounded and _matches_script(text, first):
        return {"text": text, "language": first, "confidence": confidence}
    return {"text": "", "language": first if confidence >= MIN_SCRIPT_CONFIDENCE else None,
            "confidence": confidence, "reason": "uncertain_language"}


def transcribe(recording, language=None, confirmation=False):
    from faster_whisper.audio import decode_audio

    audio = _prepare_audio(decode_audio(io.BytesIO(recording), sampling_rate=SAMPLE_RATE))
    if audio is None:
        return {"text": "", "language": language, "confidence": 0, "reason": "quiet"}
    with _lock:
        if language is None:
            token = _encoder_cache.set({})
            try:
                return _auto_transcribe(audio)
            finally:
                _encoder_cache.reset(token)
        text, sounded = _decode(audio, language, confirmation=True) if confirmation else _decode(audio, language)
        if not sounded:
            return {"text": "", "language": language, "confidence": 0, "reason": "unclear_speech"}
        return {"text": _restore_indic_script(text, language), "language": language, "confidence": 1}
