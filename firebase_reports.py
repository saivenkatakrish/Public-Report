"""Save a report receipt and its verified photo using Firebase."""

from hashlib import sha256

from firebase_admin import firestore, initialize_app, storage
from google.api_core import exceptions
from google.auth.exceptions import GoogleAuthError


class FirebaseReportStore:
    def __init__(self, project, bucket):
        app = initialize_app(
            options={"projectId": project, "storageBucket": bucket},
            name="public-report",
        )
        self.client = firestore.client(app=app)
        self.reports = self.client.collection("public_reports")
        self.bucket = storage.bucket(app=app)

    def submit(self, report, photo):
        try:
            return self._submit(report, photo)
        except (exceptions.GoogleAPIError, GoogleAuthError) as error:
            raise OSError("Firebase report storage is unavailable") from error

    def _submit(self, report, photo):
        identifier = report["id"]
        digest = sha256(photo).hexdigest()
        object_path = f"reports/{identifier}/{digest}.jpg"
        submission = {"report": report, "photoSha256": digest, "photoObject": object_path}
        document = self.reports.document(identifier)

        # Reserve the report ID before writing the photo so retries use the same object.
        try:
            update_time = document.create({**submission, "saved": False}, timeout=12).update_time
        except exceptions.Conflict:
            snapshot = document.get(timeout=12)
            stored = snapshot.to_dict()
            if stored is None:
                raise OSError("Firebase report reservation disappeared")
            if any(stored.get(key) != value for key, value in submission.items()):
                raise FileExistsError("report ID is already used")
            if stored.get("saved") is True:
                return False
            update_time = snapshot.update_time

        try:
            self.bucket.blob(object_path).upload_from_string(
                photo, content_type="image/jpeg", if_generation_match=0, timeout=20,
            )
        except exceptions.PreconditionFailed:
            # An earlier attempt uploaded the same photo.
            pass

        try:
            document.update(
                {"saved": True, "receivedAt": firestore.SERVER_TIMESTAMP},
                option=self.client.write_option(last_update_time=update_time),
                timeout=12,
            )
        except exceptions.FailedPrecondition:
            stored = document.get(timeout=12).to_dict()
            if stored and stored.get("saved") is True and all(
                stored.get(key) == value for key, value in submission.items()
            ):
                return False
            raise
        return True
