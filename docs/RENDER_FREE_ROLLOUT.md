# Render Free runtime rollout and rollback bridge

This procedure is a release gate. Do not skip Image A or roll back past it after
the runtime migration has been applied. The database migration is forward-only.

## Images

- **Image A — compatibility bridge:** build from the currently deployed
  application source (the legacy single-Uvicorn runtime), add
  `20261211_background_runtime.py` and `scripts/safe_migrate.py`, and change its
  startup to `python -m scripts.safe_migrate && python -m uvicorn app.main:app
  --host 0.0.0.0 --port ${PORT:-8000} --no-access-log`. It must contain the full
  Alembic revision graph through `20261211_background_runtime`; it must not
  start the new Worker/Beat runtime. Use immutable image tag
  `content-hunter-be:bridge-<legacy-source-sha>` and record its registry digest.
- **Image B — combined runtime:** build the current backend from this repository
  with `backend/Dockerfile`. It runs `scripts.run_web_stack`, the same guarded
  migrator, Uvicorn, and the lock-protected Worker and Beat.

The actual legacy source SHA and registry digest must be filled from Render's
deployed release before execution. This repository cannot infer either value.

## Ordered rollout

1. Read the deployed release identifier, PostgreSQL hostname/database name,
   PostgreSQL version, and current `alembic_version` using the Render dashboard
   or another approved read-only path. Confirm the hostname is the intended
   production database and the applied revision is known to Image A. Do not
   print connection strings or credentials. Stop if the database has an
   unknown/multiple revision or the migration graph differs.
2. Build Image A from the exact legacy source SHA plus the compatibility files
   above. Set `RUN_ALEMBIC_UPGRADE=false`. Deploy Image A while the schema is
   still at its existing revision. Verify Web health, confirm the migration
   gate reports no schema change, verify every pre-bridge instance has drained,
   and record Image A's immutable digest as the rollback target. Do not use an
   image predating Image A after the next step.
3. Once Image A is the active release and its digest is the approved rollback
   target, with no pre-bridge instance able to restart, set
   `RUN_ALEMBIC_UPGRADE=true` on Image A. Its next startup checks
   that the current revision is known, then runs `alembic upgrade head`. Image A
   keeps serving the legacy application, which ignores the additive columns and
   heartbeat table. Verify the new revision and schema using read-only queries;
   do not run `downgrade`.
4. Build and deploy Image B. Its migration gate recognizes the applied revision;
   Alembic has no schema change to apply. Verify Web, Worker and Beat heartbeats,
   ScanJob queue recovery and Emergency Stop before enabling any external
   publishing integration. Meta feature flags remain false.
5. If Image B fails, roll back only to the recorded Image A digest. Image A
   recognizes the new revision and its legacy application ignores the additive
   schema. Never roll back to the pre-bridge image: that image does not contain
   the new Alembic revision and cannot safely start against the advanced schema.
6. Recover forward from Image A. Do not use Alembic downgrade. Later schema
   changes require a new compatibility bridge that includes the next revision
   before it is applied.

If Image A cannot be built and verified from the exact deployed source, do not
apply this migration. The old immutable image cannot be patched by this repo.

## Gate behavior

`scripts.safe_migrate` checks every value in `alembic_version` against the
revision graph bundled in the image before invoking Alembic. An unknown revision
causes startup to fail before migration is attempted. Setting
`RUN_ALEMBIC_UPGRADE=false` performs only that compatibility check. This guard
protects Images A and B; it cannot alter the startup command embedded in an
already-published legacy image. The bridge sequence is what makes rollback
compatible.

## Local/test release gate

Use a disposable PostgreSQL database named `content_hunter_test` and a separate
Redis test instance. Before any test that migrates or resets, verify and record
the resolved hostname, database name, and `ENVIRONMENT=test`; never infer these
from a production `.env`. Do not run reset fixtures without explicit approval.
Unit tests that mock SQLAlchemy/Redis may run without either service.
