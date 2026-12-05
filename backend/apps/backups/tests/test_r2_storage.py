"""R2 adapter checked against botocore's own S3 request/response model. Nothing leaves the machine."""
import io

import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber

from apps.backups.services import BackupError
from apps.backups.storage import R2Storage


@pytest.fixture
def r2(settings):
    settings.R2_ACCOUNT_ID, settings.R2_BUCKET = "acct123", "bucket"
    settings.R2_ACCESS_KEY_ID, settings.R2_SECRET_ACCESS_KEY = "test-id", "test-secret"
    return R2Storage()


def test_r2_requests(r2):
    assert r2.client.meta.endpoint_url == "https://acct123.r2.cloudflarestorage.com"
    target = {"Bucket": "bucket", "Key": "backups/x.enc"}
    with Stubber(r2.client) as stub:
        stub.add_response("put_object", {}, {**target, "Body": b"data"})
        stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"data"), 4)}, target)
        stub.add_response("delete_object", {}, target)
        r2.put("backups/x.enc", b"data")
        assert r2.get("backups/x.enc") == b"data"
        r2.delete("backups/x.enc")
        stub.assert_no_pending_responses()


def test_r2_needs_every_setting(settings):
    settings.R2_ACCOUNT_ID, settings.R2_BUCKET = "acct123", ""
    settings.R2_ACCESS_KEY_ID, settings.R2_SECRET_ACCESS_KEY = "test-id", "test-secret"
    with pytest.raises(BackupError, match="not configured"):
        R2Storage()
