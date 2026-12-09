# Security Audit — Source-Level Review

**Status: PARTIAL. This is not a penetration test or production security certification.**

## Controls observed

- OAuth state is random, hashed in PostgreSQL, expires, is one-time consumed, and is compared with an HttpOnly cookie.
- OAuth start now travels through the frontend origin so the callback cookie can be returned through the Vercel rewrite.
- Facebook credentials are encrypted with the configured Fernet key. The key was not read or changed.
- Graph error payloads redact token-like fields; callback errors use safe reason codes and do not log access tokens or App Secret.
- Production configuration rejects SQLite and placeholder/short JWT secrets; Redis and credential encryption are validated where configured.
- Publishing is disabled by default.

## Findings to address

- The client stores the application bearer token in `localStorage`; there is no complete refresh/session revocation workflow.
- Roles are limited and authorization is not tenant-isolated across all shared source/content endpoints. Do not treat the current model as a complete SaaS RBAC boundary.
- No full audit was performed for rate limits, upload abuse, tenant enumeration, XSS/CSRF, dependency vulnerabilities or production headers.
- No production logs, secrets, database, or external account were accessed in this review.

Do not put `.env`, database files, access tokens or private media in source commits or the release ZIP.
