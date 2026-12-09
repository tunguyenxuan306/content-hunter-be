# Facebook OAuth and Page Authorization Report

**Status:** **PASS locally for the covered flow; BLOCKED for real Meta/production verification.**

## Flow reviewed

1. An administrator calls `POST /api/facebook/oauth/start`. The backend creates a random state, stores only its SHA-256 hash with expiry and one-time-consumption state, and sets the HttpOnly callback-path cookie.
2. The frontend now forces this request through its own `/api` rewrite. The Vercel origin therefore receives the cookie that must accompany the callback. Other API requests retain their existing base-URL behavior.
3. Facebook returns to the configured callback. State must match both the cookie and an unexpired, unused PostgreSQL row. The callback consumes the state before external token exchange.
4. The backend exchanges the code, verifies `/me`, reads `/me/permissions`, and calls `/me/accounts` only when `pages_show_list` is actually granted.
5. Page IDs, names, tasks and Page tokens are accepted only from the Graph response. Tokens are encrypted before storage; redirect parameters and logs do not include tokens or provider descriptions.
6. A Facebook Page source with a profile URL ID is linked only if that exact ID was returned by Graph, a Page token was present, required read scopes were granted, and a Page-token feed request returned a valid `data` list. Otherwise the source remains pending with a safe reason.

## Production callback configuration

Use this exact callback URI in Render and the Meta app:

`https://content-hunter-fe.vercel.app/api/facebook/oauth/callback`

Vercel must rewrite `/api/:path*` to the Render backend. `FRONTEND_BASE_URL` should be `https://content-hunter-fe.vercel.app`. The code falls back to that Vercel URL in production if `FRONTEND_BASE_URL` is missing, non-HTTPS, or loopback. `META_REDIRECT_URI` must match the Meta app's registered URI exactly.

## Local evidence and limitations

- Frontend tests confirm the OAuth start request uses a same-origin path and the component opts into that path.
- Backend redirect tests confirm production never falls back to localhost while local development retains `http://localhost:3000`.
- Integration coverage now asserts matching/mismatched source IDs, real permission state, encrypted token storage, and missing read permission behavior. It was not executed because the database-backed test fixture resets the PostgreSQL test schema and no isolated test database was provided.
- Production URLs were not reachable through the available online inspection tool. No claim is made that Meta returned Page `61574309810465` or that any production source is authorized.

OAuth account connection is distinct from Page/source authorization. The UI must use the source's actual `CONNECTED`/`PENDING_AUTHORIZATION` state as the authority for collection eligibility.
