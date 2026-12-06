"""Object store contract, key scheme and the local (development/test) backend.

Security properties of every backend:
* Keys are built only by `original_key()` from server-side identifiers
  (workspace id, document public id, content hash); never from user input.
  Every key starts with ``tenants/<workspace_id>/`` and every operation takes the
  caller's workspace id and refuses a key outside that prefix.
* Write-once: an existing key is never overwritten with different bytes, and the
  interface has no delete. (S3: conditional put + bucket Object Lock, runbook.)
* Integrity: the SHA-256 of the bytes is supplied on write, checked by the store
  where supported, recorded, and re-verified on every read.
* No document bytes, credentials or presigned URLs are logged or put in errors.
"""
from __future__ import annotations

import abc
import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

_KEY = re.compile(r"^tenants/(\d{1,18})/documents/[0-9a-f\-]{36}/originals/[0-9a-f]{64}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class BlobStoreError(Exception):
    """Storage failure. Messages are content-free; `retryable` marks transient faults."""
    code = "STORAGE_ERROR"

    def __init__(self, message: str = "storage operation failed", retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class InvalidBlobKey(BlobStoreError):
    code = "STORAGE_INVALID_KEY"


class BlobNotFound(BlobStoreError):
    code = "STORAGE_NOT_FOUND"


class BlobIntegrityError(BlobStoreError):
    code = "INTEGRITY_MISMATCH"


def original_key(workspace_id: int, document_public_id: str, content_sha256: str) -> str:
    """Content-addressed key of a document's original bytes. Versions of the same
    document with the same bytes (including reprocessed versions) share it."""
    key = f"tenants/{int(workspace_id)}/documents/{document_public_id}/originals/{content_sha256}"
    if not _KEY.match(key):
        raise InvalidBlobKey("invalid object key components")
    return key


def check_key(workspace_id: int, key: str) -> None:
    m = _KEY.match(key or "")
    if m is None or int(m.group(1)) != int(workspace_id):
        raise InvalidBlobKey("object key is not valid for this workspace")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BlobStore(abc.ABC):
    backend: str

    def put(self, workspace_id: int, key: str, data: bytes, sha256: str) -> None:
        check_key(workspace_id, key)
        if not _SHA.match(sha256 or "") or sha256_hex(data) != sha256 or not key.endswith(sha256):
            raise BlobIntegrityError("content hash does not match the bytes or the key")
        self._put(key, data, sha256)

    def get(self, workspace_id: int, key: str, sha256: str) -> bytes:
        check_key(workspace_id, key)
        data = self._get(key)
        if sha256_hex(data) != sha256:
            raise BlobIntegrityError("stored object does not match its recorded hash")
        return data

    @abc.abstractmethod
    def _put(self, key: str, data: bytes, sha256: str) -> None: ...

    @abc.abstractmethod
    def _get(self, key: str) -> bytes: ...

    def __repr__(self) -> str:  # never expose configuration secrets
        return f"<{type(self).__name__} backend={self.backend}>"


class LocalBlobStore(BlobStore):
    """Filesystem store for development and tests (refused in staging/production)."""
    backend = "local"

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise InvalidBlobKey("object key escapes the storage root")
        return path

    def _put(self, key: str, data: bytes, sha256: str) -> None:
        path = self._path(key)
        if path.exists():
            if sha256_hex(path.read_bytes()) == sha256:
                return  # idempotent: identical bytes already stored
            raise BlobIntegrityError("object exists with different content (write-once)")
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".upload-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o400)
            os.link(tmp, path)  # atomic, fails if a concurrent writer won
        except FileExistsError:
            if sha256_hex(path.read_bytes()) != sha256:
                raise BlobIntegrityError("object exists with different content (write-once)") from None
        except OSError:
            raise BlobStoreError("local storage write failed", retryable=True) from None
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise BlobNotFound("object not found") from None
        except OSError:
            raise BlobStoreError("local storage read failed", retryable=True) from None


def storage_enabled() -> bool:
    from core.config import settings

    return settings.STORAGE_BACKEND != "none"


_override: Optional[BlobStore] = None


def set_blob_store_for_tests(store: Optional[BlobStore]) -> None:
    global _override
    _override = store


def get_blob_store() -> BlobStore:
    from core.config import settings

    if _override is not None:
        return _override
    if settings.STORAGE_BACKEND == "local":
        return LocalBlobStore(settings.STORAGE_LOCAL_DIR)
    if settings.STORAGE_BACKEND == "s3":
        from blobstore.s3 import S3BlobStore

        return S3BlobStore.from_settings(settings)
    raise BlobStoreError("document storage is not enabled (STORAGE_BACKEND=none)")
