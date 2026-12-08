"""Object storage (Phase 3B): key scheme, tenant prefix enforcement, write-once,
integrity verification, S3 request security (botocore Stubber: no network) and
configuration guards. Synthetic bytes only."""
import base64
import hashlib
import io
import logging
import os

import pytest

from blobstore import store as bs
from blobstore.store import (BlobIntegrityError, BlobNotFound, BlobStoreError, InvalidBlobKey, LocalBlobStore,
                             original_key)
from core.config import Settings

pytestmark = pytest.mark.unit

DOC = "0b5f6a3c-1d2e-4f50-8a9b-0c1d2e3f4a5b"
DATA = b"synthetic original document bytes"
SHA = hashlib.sha256(DATA).hexdigest()


def test_keys_are_server_built_and_tenant_prefixed():
    key = original_key(7, DOC, SHA)
    assert key == f"tenants/7/documents/{DOC}/originals/{SHA}"
    for bad in [("7/../8", DOC, SHA), (7, "../../etc", SHA), (7, DOC, "abc"), (7, DOC + "/x", SHA)]:
        with pytest.raises((InvalidBlobKey, ValueError)):
            original_key(*bad)


def test_local_store_roundtrip_write_once_and_tenant_check(tmp_path):
    st = LocalBlobStore(tmp_path)
    key = original_key(7, DOC, SHA)
    st.put(7, key, DATA, SHA)
    st.put(7, key, DATA, SHA)                       # idempotent for identical bytes
    assert st.get(7, key, SHA) == DATA
    path = tmp_path / key
    assert oct(path.stat().st_mode & 0o777) == oct(0o400)
    with pytest.raises(InvalidBlobKey):              # another tenant's key, whatever the caller claims
        st.get(8, key, SHA)
    with pytest.raises(InvalidBlobKey):
        st.put(8, key, DATA, SHA)
    with pytest.raises(BlobIntegrityError):          # bytes must match the hash in the key
        st.put(7, key, b"other bytes", SHA)
    with pytest.raises(BlobNotFound):
        st.get(7, original_key(7, DOC, "0" * 64), "0" * 64)
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".upload-")]


def test_local_store_detects_tampering_and_refuses_overwrite(tmp_path):
    st = LocalBlobStore(tmp_path)
    key = original_key(7, DOC, SHA)
    st.put(7, key, DATA, SHA)
    path = tmp_path / key
    os.chmod(path, 0o600)
    path.write_bytes(b"tampered")
    with pytest.raises(BlobIntegrityError):
        st.get(7, key, SHA)
    with pytest.raises(BlobIntegrityError):          # write-once: a differing existing object is never replaced
        st.put(7, key, DATA, SHA)


def test_blob_store_has_no_delete_operation():
    assert not [n for n in dir(bs.BlobStore) if "delete" in n.lower() or "remove" in n.lower()]


# --------------------------------------------------------------------------- S3
@pytest.fixture
def s3():
    import boto3
    from botocore.stub import Stubber

    from blobstore.s3 import S3BlobStore

    client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="AKIASYNTHETICTEST000",
                          aws_secret_access_key="synthetic-secret-never-logged")
    with Stubber(client) as stub:
        yield S3BlobStore(client, "apex-synthetic-bucket", "apex", kms_key_id=None), stub, client


def _put_params(kms=None):
    p = {"Bucket": "apex-synthetic-bucket", "Key": f"apex/{original_key(7, DOC, SHA)}", "Body": DATA,
         "ContentType": "application/octet-stream", "IfNoneMatch": "*",
         "ChecksumSHA256": base64.b64encode(bytes.fromhex(SHA)).decode(), "Metadata": {"sha256": SHA}}
    if kms:
        p.update(ServerSideEncryption="aws:kms", SSEKMSKeyId=kms)
    else:
        p["ServerSideEncryption"] = "AES256"
    return p


def test_s3_put_is_encrypted_checksummed_and_conditional(s3):
    store, stub, _ = s3
    stub.add_response("put_object", {}, _put_params())
    store.put(7, original_key(7, DOC, SHA), DATA, SHA)
    stub.assert_no_pending_responses()


def test_s3_put_uses_kms_when_configured(s3):
    from blobstore.s3 import S3BlobStore

    _, stub, client = s3
    store = S3BlobStore(client, "apex-synthetic-bucket", "apex", kms_key_id="alias/apex-docs")
    stub.add_response("put_object", {}, _put_params(kms="alias/apex-docs"))
    store.put(7, original_key(7, DOC, SHA), DATA, SHA)


def test_s3_existing_object_accepted_only_with_matching_hash(s3):
    store, stub, _ = s3
    key = original_key(7, DOC, SHA)
    stub.add_client_error("put_object", "PreconditionFailed", http_status_code=412)
    stub.add_response("head_object", {"Metadata": {"sha256": SHA}})
    store.put(7, key, DATA, SHA)
    stub.add_client_error("put_object", "PreconditionFailed", http_status_code=412)
    stub.add_response("head_object", {"Metadata": {"sha256": "f" * 64}})
    with pytest.raises(BlobIntegrityError):
        store.put(7, key, DATA, SHA)


def test_s3_get_verifies_hash(s3):
    from botocore.response import StreamingBody

    store, stub, _ = s3
    key = original_key(7, DOC, SHA)
    params = {"Bucket": "apex-synthetic-bucket", "Key": f"apex/{key}", "ChecksumMode": "ENABLED"}
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(DATA), len(DATA))}, params)
    assert store.get(7, key, SHA) == DATA
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"tampered"), 8)}, params)
    with pytest.raises(BlobIntegrityError):
        store.get(7, key, SHA)


@pytest.mark.parametrize("code, status, exc, retryable", [
    ("NoSuchKey", 404, BlobNotFound, False), ("SlowDown", 503, BlobStoreError, True),
    ("AccessDenied", 403, BlobStoreError, False), ("InternalError", 500, BlobStoreError, True),
])
def test_s3_errors_are_typed_and_content_free(s3, caplog, code, status, exc, retryable):
    store, stub, _ = s3
    caplog.set_level(logging.DEBUG)
    stub.add_client_error("get_object", code, "synthetic-secret-never-logged detail", http_status_code=status)
    with pytest.raises(exc) as err:
        store.get(7, original_key(7, DOC, SHA), SHA)
    assert err.value.retryable is retryable
    text = str(err.value) + repr(store) + "\n".join(r.getMessage() for r in caplog.records)
    assert "synthetic-secret-never-logged" not in text and "AKIASYNTHETIC" not in text


def test_s3_connection_failures_are_retryable(s3):
    from botocore.exceptions import EndpointConnectionError

    from blobstore.s3 import _mapped

    assert _mapped(EndpointConnectionError(endpoint_url="https://s3.example.test"), "read").retryable


# --------------------------------------------------------------------------- configuration
@pytest.mark.parametrize("env, ok", [
    ({}, True),
    ({"STORAGE_BACKEND": "local"}, True),
    ({"STORAGE_BACKEND": "s3"}, False),                                    # bucket required
    ({"STORAGE_BACKEND": "s3", "S3_BUCKET": "b"}, True),                   # default credential chain
    ({"STORAGE_BACKEND": "s3", "S3_BUCKET": "b", "S3_ACCESS_KEY_ID": "x"}, False),   # half a key pair
    ({"STORAGE_BACKEND": "ftp"}, False),
    ({"VECTOR_SEARCH": "faiss"}, False),
])
def test_storage_settings_validation(env, ok):
    if ok:
        Settings(_env_file=None, **env)
    else:
        with pytest.raises(ValueError):
            Settings(_env_file=None, **env)


PROD = {"APP_ENV": "production", "ENABLE_AUTH": True, "ENABLE_WORKSPACES": True, "CORS_ORIGINS": "https://app.example.test",
        "JWT_SECRET_KEY": "x" * 40, "APEX_LLM_MODE": "live", "REGISTRATION_MODE": "closed",
        "BUDGET_DEFAULT_MONTHLY_COST_USD": 50.0}   # M9: both required in production


def test_local_storage_and_plain_http_endpoints_refused_in_production():
    with pytest.raises(ValueError, match="only permitted in development"):
        Settings(_env_file=None, **PROD, STORAGE_BACKEND="local")
    with pytest.raises(ValueError, match="https"):
        Settings(_env_file=None, **PROD, STORAGE_BACKEND="s3", S3_BUCKET="b", S3_ENDPOINT_URL="http://minio:9000")
    Settings(_env_file=None, **PROD, STORAGE_BACKEND="s3", S3_BUCKET="b")


def test_storage_is_inactive_by_default():
    assert Settings(_env_file=None).STORAGE_BACKEND == "none"
    bs.set_blob_store_for_tests(None)
    from core.config import settings

    if settings.STORAGE_BACKEND == "none":
        with pytest.raises(BlobStoreError, match="not enabled"):
            bs.get_blob_store()


# --------------------------------------------------------------------------- embeddings
def test_embedding_registry_refuses_content_transmitting_providers():
    from docintel import embeddings as emb

    assert emb.available_providers() == ["local-hash-v1"]
    with pytest.raises(emb.EmbeddingConfigError, match="transmits document content"):
        emb.register_provider("remote-embed-v1", object, transmits_content=True)
    with pytest.raises(emb.EmbeddingConfigError, match="unsupported"):
        emb.get_embedder("remote-embed-v1")
    e = emb.get_embedder()
    assert e.name == "local-hash-v1" and e.transmits_content is False
    texts = ["Synthetic revenue grew", "", "Synthetic churn fell"]
    assert e.embed_many(texts) == [e.embed(t) for t in texts]
    assert abs(sum(x * x for x in e.embed(texts[0])) - 1.0) < 1e-9


def test_embedding_provider_contract_is_checked():
    from docintel import embeddings as emb

    class Lying:
        name, dim, transmits_content = "local-lying-v1", 4, True

        def embed_many(self, texts):
            return [[0.0] * 4 for _ in texts]

        def embed(self, text):
            return [0.0] * 4

    emb.register_provider("local-lying-v1", Lying, transmits_content=False)
    try:
        with pytest.raises(emb.EmbeddingConfigError, match="contract"):
            emb.get_embedder("local-lying-v1")
    finally:
        emb._PROVIDERS.pop("local-lying-v1")
