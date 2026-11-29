import gzip
import ipaddress
import json
import os
import shutil
import sqlite3
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit
from photo_check import PhotoCheckUnavailable, check_photo, configured as photo_configured
from reports import MAX_PHOTO_BYTES, MAX_REPORT_BYTES, ReportStore, read_report, report_id
from speech import neural_configured, synthesize_neural, synthesize_windows
from speech_models import configured, LANGUAGES, preload_transcription_models, transcribe


PUBLIC = Path(__file__).resolve().parent / "public"
VOICE_ENGINE = shutil.which("espeak-ng")
VOICE_DLL = os.environ.get("ROADREPORT_ESPEAK_DLL", "")
MAX_AUDIO_BYTES = 8 * 1024 * 1024
FIREBASE_PROJECT = os.environ.get("PUBLIC_REPORT_FIREBASE_PROJECT", "").strip()
FIREBASE_BUCKET = os.environ.get("PUBLIC_REPORT_FIREBASE_BUCKET", "").strip()
if bool(FIREBASE_PROJECT) != bool(FIREBASE_BUCKET) or (os.environ.get("K_SERVICE") and not FIREBASE_PROJECT):
    raise RuntimeError("Set PUBLIC_REPORT_FIREBASE_PROJECT and PUBLIC_REPORT_FIREBASE_BUCKET for cloud storage")
if FIREBASE_PROJECT:
    from firebase_reports import FirebaseReportStore

    REPORTS = FirebaseReportStore(FIREBASE_PROJECT, FIREBASE_BUCKET)
else:
    REPORTS = ReportStore(os.environ.get("PUBLIC_REPORT_DB") or PUBLIC.parent / ".public-report-data" / "reports.sqlite3")
ALLOW_STAFF = os.environ.get("PUBLIC_REPORT_ALLOW_STAFF") == "1"


class RoadReportHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send_payload(self, status, content_type, payload):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if content_type == "audio/wav":
            self.send_header("Vary", "Accept-Encoding")
            encodings = self.headers.get("Accept-Encoding", "").lower().split(",")
            if any(encoding.strip() == "gzip" for encoding in encodings):
                compressed = gzip.compress(payload, compresslevel=1, mtime=0)
                if len(compressed) < len(payload):
                    payload = compressed
                    self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def json_response(self, status, data):
        self.send_payload(
            status,
            "application/json; charset=utf-8",
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
        )

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/status":
            neural_voices = sorted(language for language in LANGUAGES if neural_configured(language))
            self.json_response(200, {
                "transcription": configured(),
                "speech": bool(VOICE_ENGINE or VOICE_DLL or len(neural_voices) == len(LANGUAGES)),
                "photo": photo_configured(),
                "telugu_voice": "piper" if "te" in neural_voices else "standard",
                "neural_voices": neural_voices,
                "report_storage": "firebase" if FIREBASE_PROJECT else "sqlite",
            })
            return
        if path == "/api/reports" or path.startswith("/api/reports/"):
            if FIREBASE_PROJECT:
                self.json_response(403, {"error": "staff_access_required"})
                return
            if not ALLOW_STAFF and not ipaddress.ip_address(self.client_address[0]).is_loopback:
                self.json_response(403, {"error": "open_staff_view_on_server"})
                return
            try:
                if path == "/api/reports":
                    self.json_response(200, {"reports": REPORTS.list()})
                else:
                    suffix = path.removeprefix("/api/reports/")
                    identifier = report_id(suffix.removesuffix("/photo"))
                    photo = REPORTS.photo(identifier) if suffix.endswith("/photo") else None
                    if photo is None:
                        self.json_response(404, {"error": "photo_not_found"})
                    else:
                        self.send_payload(200, "image/jpeg", photo)
            except (ValueError, TypeError):
                self.json_response(404, {"error": "photo_not_found"})
            except (OSError, sqlite3.Error):
                self.json_response(503, {"error": "report_storage_unavailable"})
            return
        super().do_GET()

    def read_body(self, limit):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            self.json_response(400, {"error": "empty_request"})
            return None
        if length > limit:
            self.json_response(413, {"error": "request_too_large"})
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self.json_response(400, {"error": "incomplete_request"})
            return None
        return body

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/transcribe":
            self.handle_transcription()
        elif path == "/api/speak":
            self.handle_speech()
        elif path == "/api/photo-check":
            self.handle_photo_check()
        elif path == "/api/reports":
            self.handle_report()
        else:
            self.json_response(404, {"error": "not_found"})

    def photo_verdict(self, photo):
        try:
            return check_photo(photo)
        except ValueError:
            self.json_response(400, {"error": "invalid_photo"})
        except PhotoCheckUnavailable as error:
            self.log_error("Photo check unavailable (%s)", type(error.__cause__ or error).__name__)
            self.json_response(503, {"error": "photo_check_unavailable"})
        return None

    def handle_photo_check(self):
        photo = self.read_body(MAX_PHOTO_BYTES)
        if photo is None:
            return
        verdict = self.photo_verdict(photo)
        if verdict is not None:
            self.json_response(200, {"verdict": verdict})

    def handle_report(self):
        body = self.read_body(MAX_REPORT_BYTES)
        if body is None:
            return
        try:
            report, photo = read_report(body)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            self.json_response(400, {"error": "invalid_report"})
            return
        verdict = self.photo_verdict(photo)
        if verdict is None:
            return
        if verdict != "match":
            self.json_response(422, {"error": "photo_" + verdict})
            return
        try:
            created = REPORTS.submit(report, photo)
        except FileExistsError:
            self.json_response(409, {"error": "report_conflict"})
            return
        except (OSError, sqlite3.Error) as error:
            self.log_error("Report storage unavailable (%s)", type(error.__cause__ or error).__name__)
            self.json_response(503, {"error": "report_storage_unavailable"})
            return
        self.json_response(201 if created else 200, {"id": report["id"], "status": report["status"]})

    def handle_transcription(self):
        audio = self.read_body(MAX_AUDIO_BYTES)
        if audio is None:
            return
        if not configured():
            self.json_response(503, {"error": "voice_unavailable"})
            return
        language = self.headers.get("X-RoadReport-Language")
        if language not in LANGUAGES:
            language = None
        try:
            confirmation = self.headers.get("X-RoadReport-Phase") == "confirmation"
            result = transcribe(audio, language, confirmation=confirmation)
        except Exception as error:
            self.log_error("Transcription failed (%s)", type(error).__name__)
            self.json_response(422, {"error": "transcription_failed"})
            return
        if not result["text"]:
            self.log_message("Recording needs a retry (%s)", result.get("reason", "no_transcript"))
        self.json_response(200, result)

    def handle_speech(self):
        body = self.read_body(8192)
        if body is None:
            return
        try:
            request = json.loads(body)
            language = request["language"]
            message = request["text"].strip()
            if language not in LANGUAGES or not message or len(message) > 550:
                raise ValueError
        except (UnicodeError, ValueError, TypeError, KeyError, AttributeError):
            self.json_response(400, {"error": "invalid_voice_request"})
            return
        if neural_configured(language):
            try:
                audio = synthesize_neural(language, message)
            except Exception as error:
                self.log_error("Neural voice %s unavailable (%s)", language, type(error).__name__)
            else:
                self.send_payload(200, "audio/wav", audio)
                return
        if not (VOICE_ENGINE or VOICE_DLL):
            self.json_response(503, {"error": "voice_unavailable"})
            return
        try:
            if VOICE_DLL:
                payload = synthesize_windows(VOICE_DLL, language, message)
            else:
                result = subprocess.run(
                    [VOICE_ENGINE, "-v", language, "-s", "145", "--stdout", "--stdin"],
                    input=message.encode("utf-8"),
                    capture_output=True,
                    check=True,
                    timeout=6,
                )
                payload = result.stdout
        except (OSError, subprocess.SubprocessError):
            self.json_response(503, {"error": "voice_unavailable"})
            return
        self.send_payload(200, "audio/wav", payload)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    address = os.environ.get("ROADREPORT_HOST", "127.0.0.1")
    if configured():
        start = perf_counter()
        try:
            preload_transcription_models()
        except Exception as error:
            if os.environ.get("K_SERVICE"):
                raise
            print(f"Speech preload failed ({type(error).__name__})", flush=True)
        else:
            print(f"Speech models loaded in {perf_counter() - start:.1f} seconds", flush=True)
    server = ThreadingHTTPServer((address, port), RoadReportHandler)
    print(f"Public Report is ready at http://{address}:{port}", flush=True)
    server.serve_forever()
