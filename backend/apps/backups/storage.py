"""Where encrypted archives go: Cloudflare R2 (S3 API, needs boto3) or a local folder for development."""
from pathlib import Path

from django.conf import settings


class LocalStorage:
    def _path(self, key):
        root = Path(settings.BACKUP_LOCAL_DIR).resolve()
        path = (root / key).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Invalid backup key.")
        return path

    def put(self, key, data):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key):
        return self._path(key).read_bytes()

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)


class R2Storage:
    def __init__(self):
        from .services import BackupError

        if not all([settings.R2_ACCOUNT_ID, settings.R2_ACCESS_KEY_ID, settings.R2_SECRET_ACCESS_KEY, settings.R2_BUCKET]):
            raise BackupError("Cloudflare R2 is not configured (R2_* variables).")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise BackupError("The boto3 package is not installed; it is required for R2.") from exc
        self.client = boto3.client(
            "s3", endpoint_url=f"https://{settings.R2_ACCOUNT_ID}.r2.cloudflarestorage.com", region_name="auto",
            aws_access_key_id=settings.R2_ACCESS_KEY_ID, aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
            # Only send/verify S3 checksums where the operation demands it (S3-compatible stores differ);
            # integrity is checked by our own SHA-256 and authenticated encryption.
            config=Config(request_checksum_calculation="when_required", response_checksum_validation="when_required",
                          connect_timeout=15, read_timeout=120, retries={"max_attempts": 3, "mode": "standard"}))

    def put(self, key, data):
        self.client.put_object(Bucket=settings.R2_BUCKET, Key=key, Body=data)

    def get(self, key):
        return self.client.get_object(Bucket=settings.R2_BUCKET, Key=key)["Body"].read()

    def delete(self, key):
        self.client.delete_object(Bucket=settings.R2_BUCKET, Key=key)


def get_storage(name):
    return R2Storage() if name == "r2" else LocalStorage()
