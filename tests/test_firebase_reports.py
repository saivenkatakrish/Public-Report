import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core import exceptions

from firebase_reports import FirebaseReportStore


class FirebaseReportRetryTests(unittest.TestCase):
    def setUp(self):
        self.store = FirebaseReportStore.__new__(FirebaseReportStore)
        self.store.client = Mock()
        self.store.reports = Mock()
        self.store.bucket = Mock()
        self.document = self.store.reports.document.return_value
        self.photo = self.store.bucket.blob.return_value
        self.document.create.return_value = SimpleNamespace(update_time="reserved")
        self.document.get.return_value.update_time = "reserved"
        self.report = {"id": "test-report", "description": "Pothole near the market"}

    def use_existing_submission(self, saved):
        submission = self.document.create.call_args.args[0]
        self.document.get.return_value.to_dict.return_value = {**submission, "saved": saved}
        self.document.create.side_effect = exceptions.Conflict("Report already reserved")

    def test_retry_after_photo_upload_failure(self):
        self.photo.upload_from_string.side_effect = [exceptions.ServiceUnavailable("Temporary failure"), None]
        with self.assertRaises(OSError):
            self.store.submit(self.report, b"photo")
        self.document.update.assert_not_called()
        self.use_existing_submission(saved=False)

        self.assertTrue(self.store.submit(self.report, b"photo"))
        self.assertTrue(self.document.update.call_args.args[0]["saved"])
        self.assertEqual(self.photo.upload_from_string.call_count, 2)

    def test_retry_after_photo_already_uploaded(self):
        self.document.update.side_effect = [exceptions.ServiceUnavailable("Temporary failure"), None]
        with self.assertRaises(OSError):
            self.store.submit(self.report, b"photo")
        self.use_existing_submission(saved=False)
        self.photo.upload_from_string.side_effect = exceptions.PreconditionFailed("Photo already uploaded")

        self.assertTrue(self.store.submit(self.report, b"photo"))

    def test_saved_duplicate_returns_existing_and_rejects_a_different_photo(self):
        self.assertTrue(self.store.submit(self.report, b"photo"))
        self.use_existing_submission(saved=True)

        self.assertFalse(self.store.submit(self.report, b"photo"))
        with self.assertRaises(FileExistsError):
            self.store.submit(self.report, b"different photo")
        self.photo.upload_from_string.assert_called_once()
