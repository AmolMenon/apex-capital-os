# Durable document storage and asynchronous ingestion (Phase 3B)

Status: **implemented and inactive.** `STORAGE_BACKEND=none` is the default in every
environment. Activating it needs explicit approval, the prerequisites in §5, and
synthetic data only until gate G-DATA.

## 1. Architecture

```
upload ──► API (apex_app)
            ├─ size limit, tenant check, sha256, dedupe (document, bytes)
            ├─ BlobStore.put(tenants/<ws>/documents/<doc>/originals/<sha256>)   write-once
            └─ one transaction: doc_versions(status=queued, storage_key) + agent_jobs(document_ingestion)
                                                   │ 202 {version, job_id}
worker (apex_app) ◄── FOR UPDATE SKIP LOCKED claim, lease ──┘
            ├─ version: queued → processing (committed, visible), then row-locked
            ├─ BlobStore.get + sha256 re-verify
            ├─ detect → parse → anchored segments → embeddings (local provider)
            └─ one transaction: segments + version ready (or failed / rejected)
reprocess ─► new version (reprocess_of_id, same original) + new job; source version untouched
```

| Situation | Outcome |
|---|---|
| Transient storage fault (5xx, throttling, timeout, connection) on a non-final attempt | Version returns to `queued` with error code `STORAGE_UNAVAILABLE`. The job retries with exponential backoff (30 s × 2ⁿ, capped at 30 min), up to `INGEST_MAX_ATTEMPTS` (default 5). |
| Transient storage fault on the final attempt | Version `failed` with code `STORAGE_UNAVAILABLE` |
| Stored bytes do not match the recorded hash | Version `failed` with code `INTEGRITY_MISMATCH`. Never retried. |
| Original missing | Version `failed` with code `ORIGINAL_MISSING` |
| Unsafe or invalid file, or no text | Version `rejected` or `failed` with the Phase 3A code. Final; the job succeeds and reports it. |
| Worker crash or SIGKILL | The lease expires and another worker reclaims the job. Segments and `ready` commit together, so a crash never leaves partial evidence. A second worker blocks on the version row lock, then sees the final state. |
| Crash loop exhausts attempts, the job is cancelled, or an unexpected error occurs | The agent's termination hook marks the version `failed` (`INGESTION_FAILED` or `INGESTION_CANCELLED`). A version is never left pending forever. |
| Re-running a finished ingestion | No-op |

The ingestion agent is a system agent. It cannot be enqueued through the
`/api/v2/.../jobs` endpoint, and idempotency keys starting with `ingest:` are
reserved.

## 2. Evidence integrity

The database enforces these rules (migration `d0e1f2a3b4c5`) for every role
except a superuser:

- **Segments are immutable.** `UPDATE` is revoked from `apex_app`, and a trigger
  refuses updates even from the owner.
- **Segments can only be inserted into a `processing` version.** On insert, the
  segment's workspace, document and decision must match its version, and
  `text_sha256` must equal `sha256(text)`.
- **Version identity is immutable.** A version's identity, `content_sha256`,
  `size_bytes`, `storage_key` and `reprocess_of_id` never change.
- **Finished versions are frozen.** A `ready`, `failed` or `rejected` version
  cannot change. The only exception is `created_by → NULL` when a user is deleted.
- **Status transitions are restricted.** The only allowed transitions are
  `queued → processing | failed` and
  `processing → queued | ready | failed | rejected`. `ready` requires
  `segment_count` to equal the number of stored segments.
- **Reads re-check every hash.** Every read recomputes `sha256(text)`. A segment
  that fails the check is never returned by search and never verifies a quote,
  and the evidence carries `integrity_verified`.

`apex_app` has no `TRIGGER` privilege and owns nothing, so it cannot disable these
guards. Changing them requires a reviewed migration through `db-migrate`.

## 3. Storage security

**Keys**
- Keys are built only on the server, from ids and the content hash.
- Each key is prefixed with the tenant, and every operation re-checks that prefix
  against the caller's workspace.
- Keys contain no filename or user input.

**Writes**
- Writes are write-once: S3 `If-None-Match: *`; the local backend uses `link()`.
- The store interface has no delete operation.

**Integrity**
- S3 verifies `ChecksumSHA256` on upload.
- The SHA-256 is also stored as object metadata and re-verified on every read.

**Encryption**
- Every put sets SSE-KMS (`S3_KMS_KEY_ID`), or else SSE-S3 (`AES256`).
- TLS is required: configuration refuses a plain-`http` `S3_ENDPOINT_URL` in
  staging and production.

**Secrets and logs**
- Logs contain version and job ids, codes and counts only. They never contain
  document text, object keys, credentials or presigned URLs.
- Errors carry only an S3 error code (tested).
- Credentials come from `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` as secret
  environment variables, or from the platform's default credential chain.

**Local backend**
- `STORAGE_BACKEND=local` is refused in staging and production.

### Least-privilege IAM policy (runtime principal used by the API and the worker)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Sid": "ApexOriginalsReadWrite", "Effect": "Allow",
     "Action": ["s3:PutObject", "s3:GetObject"],
     "Resource": "arn:aws:s3:::<bucket>/apex/tenants/*"},
    {"Sid": "ApexKms", "Effect": "Allow",
     "Action": ["kms:GenerateDataKey", "kms:Decrypt"], "Resource": "<kms-key-arn>"}
  ]
}
```

The runtime principal has no `DeleteObject`, `ListBucket`, `PutObjectAcl`,
`PutBucketPolicy` or lifecycle permissions. Bucket configuration, which is
operator-only:
- Block Public Access on.
- `aws:SecureTransport` deny.
- Deny `PutObject` without server-side encryption.
- Versioning on.
- **Object Lock** in compliance mode, with a retention matching the evidence
  retention policy.
- Lifecycle rules owned by operators, not by the application.

## 4. Embedding providers

- Embedding providers are configured with `EMBEDDING_MODEL`. Only `local-hash-v1`
  is registered.
- The registry refuses any provider marked `transmits_content=True`, so document
  text cannot be sent to an external embedding API without a code change and
  review.
- A new local model is a registration, not a schema change. Retrieval only
  compares vectors from the same model, and existing documents adopt a new model
  by **reprocessing**.

## 5. Activation prerequisites (not done; each needs approval)

1. Bucket, KMS key and IAM principal provisioned per §3, in the approved account
   and region.
2. Credentials stored as secret environment variables on the API and on
   `apex-agent-worker` only. They must never appear in the repository or in GitHub.
3. `apex-agent-worker` deployed from `deploy/render.cutover.yaml`. Without a
   worker, uploads stay `queued`.
4. Set `STORAGE_BACKEND=s3`, `S3_BUCKET`, `S3_REGION`, and optionally
   `S3_KMS_KEY_ID` and `S3_ENDPOINT_URL`, on both services.
5. Synthetic documents only, until G-DATA.
6. Rollback: set `STORAGE_BACKEND=none`. Uploads go back to synchronous
   ingestion; stored originals and existing versions stay readable.
