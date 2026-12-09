# PPCA Readiness Report

**Status: BLOCKED — Meta approval and the complete readiness workflow are not present.**

## Current safeguards

- Public/external Page collection is guarded by `META_PUBLIC_PAGE_ACCESS_ENABLED`, which defaults to false.
- Managed Pages use a Page token returned by `/me/accounts`; the Page source callback now verifies feed access with that Page token before marking a matching source connected.
- The collection adapter does not scrape Facebook pages or download/reuse remote media.

## Missing before PPCA readiness can be called complete

- A persisted PPCA lifecycle (`Not Requested`, `Pending Review`, `Approved`, `Rejected`, `Revoked`, `Restricted`).
- Per-endpoint capability registry and explicit scope/App Review checks.
- An admin workflow to record/recheck Meta approval and safely disable a revoked capability.
- Production verification of the exact Graph API endpoint, token type and access level approved for this app.
- UI guidance and tests for approved/rejected/revoked states.

Do not enable `META_PUBLIC_PAGE_ACCESS_ENABLED` based only on OAuth scopes or presence of credentials. No PPCA approval was observed or claimed in this audit.
