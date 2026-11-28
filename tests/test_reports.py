"""The report endpoint stores only matching pothole photos."""

import base64
import io
import json
import tempfile
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

import server
from reports import ReportStore


class QuietHandler(server.RoadReportHandler):
    def log_message(self, *args):
        pass


class ReportUploadTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        folder = resources.enter_context(tempfile.TemporaryDirectory())
        self.store = ReportStore(Path(folder) / "reports.sqlite3")
        resources.enter_context(patch.object(server, "REPORTS", self.store))
        listener = resources.enter_context(server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler))
        thread = Thread(target=listener.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(listener.shutdown)
        self.endpoint = f"http://127.0.0.1:{listener.server_port}/api/reports"
        with io.BytesIO() as buffer:
            Image.new("RGB", (160, 160), color=(100, 120, 145)).save(buffer, "JPEG")
            self.jpeg = buffer.getvalue()
        self.report = {
            "id": str(uuid.uuid4()),
            "category": "pothole",
            "description": "A pothole in the left lane",
            "language": "en",
            "landmark": "Near the east gate of Gandhi Market",
            "gps": None,
            "reportedAt": "2026-11-27T12:00:00Z",
            "photo": base64.b64encode(self.jpeg).decode(),
        }

    def upload(self):
        data = json.dumps(self.report).encode()
        request = Request(self.endpoint, data=data, headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            return response.code, json.load(response)

    def test_wrong_and_uncertain_photos_do_not_create_reports(self):
        for verdict in ("mismatch", "uncertain"):
            with self.subTest(verdict=verdict), patch.object(server, "check_photo", return_value=verdict):
                self.assertEqual(self.upload(), (422, {"error": "photo_" + verdict}))
        self.assertEqual(self.store.list(), [])

    def test_correct_photo_stores_once_and_retry_returns_same_id(self):
        receipt = {"id": self.report["id"], "status": "New"}
        with patch.object(server, "check_photo", return_value="match"):
            self.assertEqual(self.upload(), (201, receipt))
            self.assertEqual(self.upload(), (200, receipt))
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.store.photo(self.report["id"]), self.jpeg)

    def test_hosted_staff_report_reads_require_access(self):
        with patch.object(server, "FIREBASE_PROJECT", "test-project"):
            for path in ("", f"/{self.report['id']}/photo"):
                with self.subTest(path=path):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(self.endpoint + path, timeout=3)
                    self.assertEqual(error.exception.code, 403)
                    error.exception.close()


if __name__ == "__main__":
    unittest.main()
