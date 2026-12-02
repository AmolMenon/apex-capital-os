"""S3-compatible backend (AWS S3, or any S3 API via S3_ENDPOINT_URL).

* Server-side encryption on every put (SSE-KMS with S3_KMS_KEY_ID, else AES256).
* Write-once: ``If-None-Match: *`` conditional put; an existing object is accepted
  only if its recorded SHA-256 matches. The IAM policy grants PutObject/GetObject
  on the key prefix only (no Delete, no List); see docs/runbooks/object-storage.md.
* Integrity: ``ChecksumSHA256`` is verified by S3 on upload; the hash is also
  stored as object metadata and re-verified by BlobStore.get on every read.
* Credentials come from settings or the default AWS chain (instance/task role);
  they are never logged, included in errors or repr. Botocore errors are reduced
  to a code and a retryable flag.
"""
from __future__ import annotations

import base64

from blobstore.store import BlobIntegrityError, BlobNotFound, BlobStore, BlobStoreError

_RETRYABLE_CODES = {"SlowDown", "ServiceUnavailable", "InternalError", "RequestTimeout", "RequestTimeTooSkewed",
                    "ThrottlingException", "503", "500"}


class S3BlobStore(BlobStore):
    backend = "s3"

    def __init__(self, client, bucket: str, prefix: str = "apex", kms_key_id=None):
        self._client = client
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._kms_key_id = kms_key_id

    @classmethod
    def from_settings(cls, s) -> "S3BlobStore":
        import boto3
        from botocore.config import Config

        cfg = Config(connect_timeout=s.STORAGE_TIMEOUT_SECONDS, read_timeout=s.STORAGE_TIMEOUT_SECONDS,
                     retries={"max_attempts": 3, "mode": "standard"}, signature_version="s3v4")
        kwargs = {"region_name": s.S3_REGION, "endpoint_url": s.S3_ENDPOINT_URL, "config": cfg}
        if s.S3_ACCESS_KEY_ID:
            kwargs.update(aws_access_key_id=s.S3_ACCESS_KEY_ID, aws_secret_access_key=s.S3_SECRET_ACCESS_KEY)
        return cls(boto3.client("s3", **kwargs), s.S3_BUCKET, s.S3_KEY_PREFIX, s.S3_KMS_KEY_ID)

    def _object_key(self, key: str) -> str:
        return f"{self._prefix}/{key}" if self._prefix else key

    def _put(self, key: str, data: bytes, sha256: str) -> None:
        params = {"Bucket": self._bucket, "Key": self._object_key(key), "Body": data,
                  "ContentType": "application/octet-stream", "IfNoneMatch": "*",
                  "ChecksumSHA256": base64.b64encode(bytes.fromhex(sha256)).decode(),
                  "Metadata": {"sha256": sha256}}
        if self._kms_key_id:
            params.update(ServerSideEncryption="aws:kms", SSEKMSKeyId=self._kms_key_id)
        else:
            params["ServerSideEncryption"] = "AES256"
        try:
            self._client.put_object(**params)
        except Exception as exc:  # noqa: BLE001
            code = _code(exc)
            if code in ("PreconditionFailed", "412", "ConditionalRequestConflict"):
                self._accept_existing(key, sha256)
                return
            raise _mapped(exc, "write") from None

    def _accept_existing(self, key: str, sha256: str) -> None:
        try:
            head = self._client.head_object(Bucket=self._bucket, Key=self._object_key(key))
        except Exception as exc:  # noqa: BLE001
            raise _mapped(exc, "read") from None
        if (head.get("Metadata") or {}).get("sha256") != sha256:
            raise BlobIntegrityError("object exists with different content (write-once)")

    def _get(self, key: str) -> bytes:
        try:
            obj = self._client.get_object(Bucket=self._bucket, Key=self._object_key(key), ChecksumMode="ENABLED")
            return obj["Body"].read()
        except Exception as exc:  # noqa: BLE001
            raise _mapped(exc, "read") from None


def _code(exc) -> str:
    response = getattr(exc, "response", None) or {}
    return str((response.get("Error") or {}).get("Code") or "")


def _mapped(exc, op: str) -> BlobStoreError:
    from botocore.exceptions import BotoCoreError, ClientError

    if isinstance(exc, ClientError):
        code = _code(exc)
        if code in ("NoSuchKey", "404", "NotFound"):
            return BlobNotFound("object not found")
        return BlobStoreError(f"object storage {op} failed ({code or 'error'})", retryable=code in _RETRYABLE_CODES)
    if isinstance(exc, BotoCoreError):  # connection, timeout, credential resolution
        return BlobStoreError(f"object storage {op} failed ({type(exc).__name__})", retryable=True)
    return BlobStoreError(f"object storage {op} failed", retryable=False)
