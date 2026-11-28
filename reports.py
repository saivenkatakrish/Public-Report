"""Store complete Public Report records and photos in one transaction."""

import base64
import binascii
import json
import math
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


CATEGORIES = {"pothole"}
LANGUAGES = {"en", "te", "hi", "kn", "ta", "mr", "bn"}
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_REPORT_BYTES = 3 * 1024 * 1024


def report_id(value):
    canonical = str(uuid.UUID(value))
    if canonical != value:
        raise ValueError("invalid report ID")
    return canonical


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("invalid report text")
    return value.strip()


def _coordinate(value, minimum, maximum):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError("invalid location")
    return value


def read_report(body):
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("expected report object")
    identifier = report_id(data["id"])
    category = _text(data["category"], 20)
    language = _text(data["language"], 5)
    if category not in CATEGORIES or language not in LANGUAGES:
        raise ValueError("invalid category or language")
    reported_at = datetime.fromisoformat(_text(data["reportedAt"], 40).replace("Z", "+00:00"))
    if reported_at.tzinfo is None:
        raise ValueError("report timestamp must include a timezone")
    gps = data.get("gps")
    if gps is not None:
        if not isinstance(gps, dict):
            raise ValueError("invalid GPS")
        gps = {
            "latitude": _coordinate(gps["latitude"], -90, 90),
            "longitude": _coordinate(gps["longitude"], -180, 180),
            "accuracyMeters": _coordinate(gps["accuracyMeters"], 0, 100_000),
        }
    try:
        photo = base64.b64decode(data["photo"], validate=True)
    except (TypeError, ValueError, binascii.Error) as error:
        raise ValueError("invalid photo") from error
    if not 128 <= len(photo) <= MAX_PHOTO_BYTES or not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
        raise ValueError("expected a JPEG photo")
    report = {
        "id": identifier,
        "category": category,
        "description": _text(data["description"], 1200),
        "landmark": _text(data["landmark"], 1200),
        "language": language,
        "gps": gps,
        "reportedAt": reported_at.astimezone(timezone.utc).isoformat(),
        "status": "New",
    }
    return report, photo


class ReportStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        try:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY, details TEXT NOT NULL, photo BLOB NOT NULL,
                    received_at TEXT NOT NULL
                )"""
            )
            with connection:
                yield connection
        finally:
            connection.close()

    def submit(self, report, photo):
        details = json.dumps(report, ensure_ascii=False, sort_keys=True)
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO reports VALUES (?, ?, ?, ?)",
                (report["id"], details, photo, now),
            )
            if cursor.rowcount:
                return True
            stored = connection.execute(
                "SELECT details, photo FROM reports WHERE id = ?", (report["id"],)
            ).fetchone()
            if stored != (details, photo):
                raise FileExistsError("report ID is already used")
        return False

    def list(self):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT details FROM reports ORDER BY received_at DESC LIMIT 100"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def photo(self, identifier):
        with self.connect() as connection:
            row = connection.execute("SELECT photo FROM reports WHERE id = ?", (identifier,)).fetchone()
        return row[0] if row else None
