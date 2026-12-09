# Facebook Publishing Report

**Status: implementation present; production operation is unverified and remains disabled.** This report describes source-code checks only. No real Facebook post was created during this review.

## End-to-end flow found in source

1. The frontend confirms before immediate publishing or retry. It treats HTTP 202 as queued and does not report publication success.
2. FastAPI accepts only active approved posts, checks the selected destination and prevents a second schedule record for the same post. Scheduling and history are persisted in PostgreSQL.
3. Celery claims due work with a conditional database update, creates a uniquely keyed attempt, and rechecks Page ownership/connection, token expiry, granted permissions, Page tasks, encrypted token availability, media rights, and content snapshot before making a Graph request.
4. The production adapter calls the official Graph API only when `META_PUBLISHING_ENABLED=true`; the development adapter always refuses to publish.
5. A confirmed Graph response containing a post ID is required before `PUBLISHED` is recorded. Definite Graph rejections are `FAILED`. Timeouts, network failures, server failures, missing result IDs, and stale worker claims are ambiguous and require reconciliation; they are not automatically retried.

The schedule row is unique per source post, publish claims are atomic, attempts have unique idempotency keys, and an ambiguous attempt cannot use the normal retry endpoint. Meta does not provide an idempotency key for these Page writes; therefore the application favors manual reconciliation over blind replay after an uncertain result. This avoids an automatic duplicate but cannot prove whether a remote write occurred if Meta's response is lost.

## Official Graph API operations and permissions

- Text post: `POST /{page-id}/feed` with the Page access token and message.
- Single image: `POST /{page-id}/photos` with private uploaded bytes and caption.
- Multiple images: upload each image unpublished to `/{page-id}/photos`, then attach the returned photo IDs to one `/{page-id}/feed` post.
- Supported upload formats are JPEG and PNG, up to Meta's documented 10 MB maximum per photo. Meta recommends PNG at or below 1 MB for best rendering; this is not a hard API limit. Videos are not implemented.
- Publishing requires a Page returned for the connected person, an unexpired Page token, Page task `CREATE_CONTENT` or `MANAGE`, and the granted `pages_show_list`, `pages_read_engagement`, and `pages_manage_posts` scopes. `pages_read_user_content` is separately requested for the authorized content-reading feature; PPCA is not substituted for a managed-Page permission.

These permission requirements were cross-checked against Meta's current [Page Feed v27.0 reference](https://developers.facebook.com/docs/graph-api/reference/page/feed/) and [Page Photos v27.0 reference](https://developers.facebook.com/docs/graph-api/reference/page/photos/). Verify them again against the exact app type and Graph API version before deployment or review.

## Security and access controls checked

- OAuth state is single-use and bound to an HttpOnly cookie; tokens stay server-side and are encrypted at rest.
- Graph tokens are sent in the Authorization header and redacted in HTTP logs/error payloads.
- Publishing API routes require an authenticated user; Page selection/settings are administrator-only, and schedule history is owner-scoped for non-admins.
- Page permission and token state are rechecked at Page selection and immediately before worker publishing.
- Every publishing action is audited; attempts and error codes are retained without access tokens.
- Real publishing remains off by default. No environment or deployment setting was changed during this review.

## Verification performed in this review

- Backend non-database unit tests: 19 passed, including Meta text/photo/multi-photo request formatting, documented photo-size boundaries, timeout no-replay, OAuth redirects, token-redaction behavior, and PostgreSQL test-target safety.
- Backend compile check: passed.
- Frontend tests: 16 passed; lint, TypeScript, and production build passed.
- Database-backed API/worker tests were not run: no PostgreSQL server was listening on local port 5432, the Docker daemon was unavailable, and no isolated `TEST_DATABASE_URL` was configured. The test fixture refuses to start without a dedicated `_test` database and explicit disposable-database confirmation.
- No real Meta OAuth, permission grant, Page token, Page readback, worker/Beat health, or production deployment was available to verify.
- No live Page was posted to, manually or automatically.

## Remaining before production acceptance

1. Supply Meta app credentials through the production secret store and verify the exact HTTPS OAuth callback.
2. Grant/review the scopes and verify Page task access on a dedicated Page the operator is authorized to manage.
3. Run the new GitHub Actions workflow against its isolated PostgreSQL `_test` service and resolve any failures.
4. Verify production PostgreSQL, Redis, Celery Worker/Beat health, media storage, and token encryption configuration.
5. With explicit operator authorization, run one controlled real text post on a designated test Page; verify its Graph API Post ID and read it back from Facebook. Test image publishing separately if required.
6. Keep `META_PUBLISHING_ENABLED=false` until all above checks pass. PPCA is a separate feature and is not an approval prerequisite for posting to the user's own authorized Page.
