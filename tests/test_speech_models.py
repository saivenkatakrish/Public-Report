"""Keep quiet speech and uncertain language guesses from becoming silent failures."""

import unittest
from unittest.mock import patch

import numpy as np

import speech_models as speech


class SpeechRecognitionTests(unittest.TestCase):
    def test_quiet_audio_is_trimmed_and_amplified(self):
        samples = np.arange(16000, dtype=np.float32)
        quiet = (.001 * np.sin(samples * .08)).astype(np.float32)
        audio = np.concatenate((np.zeros(16000, dtype=np.float32), quiet, np.zeros(16000, dtype=np.float32)))
        prepared = speech._prepare_audio(audio)
        self.assertIsNotNone(prepared)
        self.assertLess(prepared.size, audio.size)
        self.assertGreater(float(np.max(np.abs(prepared))), .01)
        self.assertIsNone(speech._prepare_audio(np.zeros(16000, dtype=np.float32)))

    def test_uncertain_language_recovers_a_telugu_road_phrase(self):
        phrase = "మా రోడ్డు మీద పెద్ద గుంత ఉంది."
        with (
            patch.object(speech, "TELUGU_PATH", "test-model"),
            patch.object(speech, "_prepare_audio", return_value=np.ones(16000, dtype=np.float32)),
            patch("faster_whisper.audio.decode_audio"),
            patch.object(speech, "rank_languages", return_value=[("en", .01), ("te", .001)]),
            patch.object(speech, "_decode", return_value=(phrase, True)) as decoder,
        ):
            result = speech.transcribe(b"recording")
        self.assertEqual(result["language"], "te")
        self.assertEqual(result["text"], phrase)
        self.assertEqual(decoder.call_args.args[1], "te")

    def test_unrelated_telugu_guess_stays_a_retry(self):
        with (
            patch.object(speech, "TELUGU_PATH", "test-model"),
            patch.object(speech, "_prepare_audio", return_value=np.ones(16000, dtype=np.float32)),
            patch("faster_whisper.audio.decode_audio"),
            patch.object(speech, "rank_languages", return_value=[("en", .01), ("te", .001)]),
            patch.object(speech, "_decode", return_value=("మంచి రోజు", True)),
        ):
            result = speech.transcribe(b"recording")
        self.assertEqual(result["text"], "")
        self.assertEqual(result["reason"], "uncertain_language")

    def test_kannada_pothole_phrase_wins_after_a_weak_english_guess(self):
        phrase = "ರಸ್ತೆಯಲ್ಲಿ ದೊಡ್ಡ ಗುಂಡಿ ಇದೆ."
        with (
            patch.object(speech, "rank_languages", return_value=[("en", .29), ("kn", .25)]),
            patch.object(speech, "_decode", side_effect=[("There is a road", True), (phrase, True)]),
        ):
            result = speech._auto_transcribe(np.ones(16000, dtype=np.float32))
        self.assertEqual(result["language"], "kn")
        self.assertEqual(result["text"], phrase)

    def test_unreliable_landmark_is_not_filled(self):
        with (
            patch.object(speech, "_prepare_audio", return_value=np.ones(16000, dtype=np.float32)),
            patch("faster_whisper.audio.decode_audio"),
            patch.object(speech, "_decode", return_value=("మార్కెట్ దగ્", False)),
        ):
            result = speech.transcribe(b"recording", "te")
        self.assertEqual(result["text"], "")
        self.assertEqual(result["reason"], "unclear_speech")

    def test_high_confidence_kannada_uses_kannada_script(self):
        with (
            patch.object(speech, "rank_languages", return_value=[("kn", .99)]),
            patch.object(speech, "_decode", return_value=("रस्तेयल्ली गुंडि इदे", True)),
        ):
            result = speech._auto_transcribe(np.ones(16000, dtype=np.float32))
        self.assertEqual(result["language"], "kn")
        self.assertIn("ಗುಂಡಿ", result["text"])

    def test_bengali_script_keeps_latin_landmark_names(self):
        self.assertEqual(speech._restore_indic_script("नया रास्ता Gandhi Market", "bn"), "নযা রাস্তা Gandhi Market")


if __name__ == "__main__":
    unittest.main()
