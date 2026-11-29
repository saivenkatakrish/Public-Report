import ctypes
import hashlib
import io
import json
import os
import unicodedata
from functools import lru_cache
from pathlib import Path
from threading import Lock
import wave


_lock = Lock()
_engine = None
_sample_rate = None
_callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
TELUGU_VOICE_FILENAME = "te_IN-padmavathi-medium.onnx"
PIPER_VOICES = {
    "te": TELUGU_VOICE_FILENAME,
    "en": "en_US-lessac-medium.onnx",
    "hi": "hi_IN-priyamvada-medium.onnx",
}
RASA_MODEL = "vits_rasa_13_int8.onnx"
RASA_SPEAKERS = {"bn": 2, "kn": 8, "mr": 12, "ta": 18}
_neural_lock = Lock()


def _voice_folder(language):
    folder = os.environ.get("PUBLIC_REPORT_NEURAL_VOICES", "models/voice")
    if language == "te":
        folder = os.environ.get("PUBLIC_REPORT_TELUGU_VOICE", folder)
    return Path(folder)


def _prompt_file(language, message):
    key = hashlib.sha256(message.encode("utf-8")).hexdigest()
    return _voice_folder("en") / "prompts" / f"{language}-{key}.wav"


def neural_configured(language):
    folder = _voice_folder(language)
    if language in PIPER_VOICES:
        model = folder / PIPER_VOICES[language]
        return model.is_file() and model.with_suffix(".onnx.json").is_file()
    return language in RASA_SPEAKERS and all((folder / name).is_file() for name in (RASA_MODEL, "vocab.json"))


@lru_cache(maxsize=3)
def _load_piper(language):
    from piper import PiperVoice

    return PiperVoice.load(_voice_folder(language) / PIPER_VOICES[language])


def _piper(language, text):
    from piper import SynthesisConfig

    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        _load_piper(language).synthesize_wav(
            text, audio, syn_config=SynthesisConfig(length_scale=1.04, volume=.88)
        )
    return output.getvalue()


@lru_cache(maxsize=1)
def _load_rasa():
    import onnxruntime

    folder = _voice_folder("kn")
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = min(3, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    model = onnxruntime.InferenceSession(str(folder / RASA_MODEL), sess_options=options, providers=["CPUExecutionProvider"])
    vocab = json.loads((folder / "vocab.json").read_text(encoding="utf-8"))
    return model, vocab


def _rasa(language, text):
    import numpy as np

    model, vocab = _load_rasa()
    tokens = [0]
    for character in text:
        if character in vocab and character not in "\u200c\u200d":
            tokens.extend((vocab[character], 0))
    if len(tokens) < 3:
        raise ValueError("The voice has no matching text")
    waveform = model.run(None, {
        "input_ids": np.asarray([tokens], dtype=np.int64),
        "speaker_id": np.asarray([RASA_SPEAKERS[language]], dtype=np.int64),
        "emotion_id": np.asarray([0], dtype=np.int64),
    })[0].reshape(-1)
    if waveform.size < 100 or not np.isfinite(waveform).all():
        raise ValueError("The voice did not return audio")
    waveform *= min(.88, .95 / max(.01, float(np.max(np.abs(waveform)))))
    fade = np.linspace(0, 1, 96, dtype=np.float32)
    waveform[:96] *= fade
    waveform[-96:] *= fade[::-1]
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        audio.writeframes((waveform * 32767).astype("<i2").tobytes())
    return output.getvalue()


@lru_cache(maxsize=32)
def synthesize_neural(language, message):
    prompt = _prompt_file(language, message)
    if prompt.is_file():
        return prompt.read_bytes()
    text = unicodedata.normalize("NFC", message).replace("…", ".")
    with _neural_lock:
        return _piper(language, text) if language in PIPER_VOICES else _rasa(language, text)


def prepare_prompts(source):
    copy = json.loads(Path(source).read_text(encoding="utf-8"))
    for language, words in copy["words"].items():
        photo_messages = copy["potholePrompts"][language]
        for message in (
            words["location"],
            copy["addressReview"][language]["prompt"],
            words["photo"],
            words["saved"],
            words["precise"],
            words["retry"],
            words["retake"],
            photo_messages["mismatch"],
            photo_messages["uncertain"],
        ):
            target = _prompt_file(language, message)
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_suffix(".partial")
                temporary.write_bytes(synthesize_neural(language, message))
                temporary.replace(target)


def _load(library_path):
    path = Path(library_path).resolve()
    with os.add_dll_directory(str(path.parent)):
        engine = ctypes.CDLL(str(path))
    engine.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    engine.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
    engine.espeak_SetSynthCallback.argtypes = [_callback_type]
    engine.espeak_SetSynthCallback.restype = None
    engine.espeak_SetParameter.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    engine.espeak_Synth.argtypes = [
        ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int, ctypes.c_uint,
        ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
    ]
    # eSpeak NG retrieval output in synchronous mode.
    sample_rate = engine.espeak_Initialize(2, 0, os.fsencode(path.parent), 0)
    if sample_rate <= 0:
        raise OSError("Could not initialize eSpeak NG")
    return engine, sample_rate


def synthesize_windows(library_path, language, message):
    global _engine, _sample_rate
    if os.name != "nt":
        raise OSError("The eSpeak NG DLL is for Windows")
    with _lock:
        if _engine is None:
            _engine, _sample_rate = _load(library_path)
        if _engine.espeak_SetVoiceByName(language.encode("ascii")) != 0:
            raise OSError("The requested voice is unavailable")
        _engine.espeak_SetParameter(1, 145, 0)
        samples = []

        @_callback_type
        def audio_callback(audio, count, _events):
            if audio and count:
                samples.append(ctypes.string_at(audio, count * 2))
            return 0

        _engine.espeak_SetSynthCallback(audio_callback)
        data = message.encode("utf-8") + b"\0"
        result = _engine.espeak_Synth(data, len(data), 0, 1, 0, 1, None, None)
        if result != 0 or not samples:
            raise OSError("eSpeak NG could not synthesize this message")
        output = io.BytesIO()
        with wave.open(output, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(_sample_rate)
            file.writeframes(b"".join(samples))
        return output.getvalue()
