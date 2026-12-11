# Content Hunter audit and completion report

Date: 2026-12-11

## Overall status

**PARTIAL.** The storage configuration change, mocked S3 operations, targeted backend unit tests, and frontend checks completed. A full API/database integration audit was not run because the integration test fixture drops and recreates the PostgreSQL `public` schema. No dedicated test database and explicit reset authorization were provided. Production services and data were not contacted.

## Findings and changes

### Backblaze B2 storage

- The existing adapter uses `boto3` S3 `put_object`, `get_object`, and `delete_object`; B2 is supported through its S3-compatible API without another dependency.
- The client previously did not receive a signing region. Added `S3_REGION` to settings and passed it to `boto3.client`.
- Added `S3_REGION` to the backend environment example, Render web service configuration, and the worker and Beat references. Existing endpoint, key, and bucket variables remain wired to all three services.
- The endpoint must be the HTTPS S3 endpoint shown in the B2 bucket details, without the bucket path, in the form `https://s3.<region>.backblazeb2.com`. Set `S3_REGION` to the exact `<region>` part of that endpoint. The actual endpoint was not provided during this audit, so the bucket's literal region cannot be determined here. Backblaze documents this endpoint format and examples such as `us-west-004` in its [S3-compatible API guide](https://www.backblaze.com/docs/cloud-storage-call-the-s3-compatible-api).
- `S3_BUCKET` is the bucket name `content-hunter-media`. `S3_ACCESS_KEY` must contain the Application Key ID; `S3_SECRET_KEY` must contain its corresponding Application Key value. Do not use the master application key. Keep the bucket private.
- Production fails closed if persistent storage configuration is missing or incomplete; it does not fall back to Render's ephemeral filesystem. Local filesystem fallback remains for development/test environments.
- Media is not exposed as a public B2 URL and the application does not currently generate presigned URLs. Authenticated API routes stream media through the backend and check record ownership before reading or deleting. Admins are intentionally allowed to administer records across owners by the existing access policy.
- Upload creates a media object and, for supported images, a WebP thumbnail. Existing compensation attempts remove both objects if storage upload or database persistence fails. Delete sends object deletes to the configured bucket and only marks the database record deleted after successful object deletion.

### Publishing state

- Found that single-photo publishing treated a returned photo `id` as proof that a Facebook post existed when `post_id` was missing. Changed the adapter to require Meta's explicit `post_id`; a response with only a photo ID now yields an ambiguous `META_POST_ID_MISSING` result instead of marking the post published. Added a mocked regression test.
- Existing worker logic records a successful publish only after the publisher returns a non-empty Facebook post ID. Network failures after a publish request starts remain ambiguous and require reconciliation; automatic replay is not used for ambiguous outcomes.

### Celery source scans

- The API and periodic Beat scan paths previously checked for an active job without serializing admission, allowing concurrent requests to queue duplicate scans. The periodic path also enqueued before committing the job row, so a fast worker could receive a task before the row became visible.
- Both admission paths now lock the source row before checking active jobs. The periodic path commits the job before enqueueing and marks it failed if Redis/Celery enqueueing raises. The worker atomically claims only `QUEUED` jobs, so duplicate task deliveries cannot process the same scan concurrently. Added an API regression test for repeated requests reusing an active job; this database-backed test was not run because the suite's global fixture resets PostgreSQL.

## Files changed

- `app/core/config.py`
- `app/services/storage.py`
- `app/workers/tasks.py`
- `app/api/sources.py`
- `app/integrations/meta.py`
- `tests/test_phase2.py`
- `unit_tests/test_storage_s3.py`
- `unit_tests/test_meta_publisher.py`
- `.env.example`
- `docs/ENVIRONMENT_VARIABLES.md`
- `render.yaml`

No dependency was added. `boto3` was already in `requirements.txt`. No frontend source files were changed.

## Verification results

| Check | Result | Notes |
|---|---|---|
| Backend isolated unit suite | **PASS** | 46 passed. Includes mocked S3 operations and B2 HTTPS endpoint/region configuration checks. |
| Backend compile | **PASS** | `python -m compileall -q app unit_tests tests`. |
| Frontend Vitest | **PASS** | 7 files, 20 tests passed. |
| Frontend ESLint | **PASS** | `npm run lint`. |
| Frontend TypeScript | **PASS** | `npx tsc --noEmit`. |
| Frontend production build | **PASS** | `npm run build`. |
| Diff whitespace check | **PASS** | `git diff --check`. |
| Full backend API/integration suite | **BLOCKED** | `tests/conftest.py` drops and recreates PostgreSQL `public`, then runs migrations. It was not invoked without a separately verified `content_hunter_test` database and explicit reset confirmation. |
| Live B2 connectivity / credentials | **NOT TESTED** | No bucket request was made; credentials were not inspected or emitted. |
| Render deployment behavior | **NOT TESTED** | Blueprint references were checked in source only; no deployment or production setting was changed. |
| Meta API / email / scheduled production task | **NOT TESTED** | No external requests or side effects were made. |
| Manual responsive/UI review | **NOT TESTED** | Automated frontend tests, lint, typecheck, and build passed. |

The backend suite produced dependency deprecation warnings from `python-jose` and pytest cache permission warnings; all 46 tests passed.

## Render environment variables

Add or verify these variables on the Render **web service**. The Blueprint passes them to the worker and Beat services.

| Variable | Value to supply (no secret shown) |
|---|---|
| `S3_ENDPOINT_URL` | HTTPS S3 endpoint copied from the B2 bucket details, without a bucket path |
| `S3_REGION` | Region token from that endpoint, exactly as shown by Backblaze |
| `S3_BUCKET` | `content-hunter-media` |
| `S3_ACCESS_KEY` | Backblaze Application Key ID |
| `S3_SECRET_KEY` | Corresponding Backblaze Application Key value; store as a Render secret |

## Remaining work and operational steps

1. Copy the endpoint and region from the B2 bucket details into Render, enter the bucket name, and enter the Application Key ID/value in the matching fields. Do not paste the secret into chat, source, or logs.
2. Confirm the bucket stays private and the Application Key is restricted to this bucket with only the required object operations.
3. Before running backend API integration tests, provide/verify an isolated database named `content_hunter_test` and explicitly authorize the test fixture reset. The current integration fixture destructively recreates its target schema.
4. Run a controlled upload, thumbnail read, authenticated download, and delete against the intended non-production B2 bucket after credentials are configured.

## Remaining risks and audit limits

- The B2 endpoint and region values are account-specific and were not supplied, so only the correct derivation and wiring were verified.
- The full API-level owner-isolation, database rollback, migration compatibility, scheduler/worker, and emergency-stop flows remain **PARTIAL / NOT TESTED** at integration level. Code paths were reviewed selectively; the database-backed tests were not run.
- Storage and database operations cannot share a transaction. Existing cleanup is compensating and best-effort; an outage during cleanup can leave an object requiring operator cleanup.
- No live B2 permission validation was performed. A bucket configured as public in the provider console would violate the expected privacy boundary even though the application itself does not create public URLs.
- Presigned URLs are not implemented. Current file and thumbnail URLs require application authentication and stream bytes through the backend.
- No migration was run, no production settings were edited, and no code was committed, pushed, or deployed.
