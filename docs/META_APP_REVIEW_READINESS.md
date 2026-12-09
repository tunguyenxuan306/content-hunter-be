# Meta App Review Readiness — Draft, Not Submission-Ready

**No Meta permission or feature approval is claimed.** The local app currently keeps `META_PUBLISHING_ENABLED=false` and `META_PUBLIC_PAGE_ACCESS_ENABLED=false`. No live Graph API call, review-user test, publication, or production verification was performed. Do not paste real reviewer credentials, access tokens, or bootstrap codes into this document.

## Permission and feature scope

| Access | Actual code use | Readiness |
|---|---|---|
| `pages_show_list` | `GET /me/accounts` Page discovery/selection after Facebook OAuth | Code path exists; no live permission grant verified. |
| `pages_read_engagement` | Managed-Page feed/available engagement fields and Page publishing prerequisites | Code path checks for the scope; no live result verified. |
| `pages_read_user_content` | Reading posts from a Page returned for the connected account and verified against the matching Page token/task | Only used for managed Pages. External Page reading does not fall back to it. |
| `pages_manage_posts` | Intended official API publishing of text and Page photos; worker checks permission and Page task | Real publishing is disabled and has not been tested. Do not submit or enable until end-to-end testing on a specifically authorized test Page succeeds. |
| Page Public Content Access (PPCA) | Intended separate public-data capability for Pages the user does not manage | Not implemented as a complete capability lifecycle; feature stays off. Do not request as if active. |

The OAuth code requests the four permissions above because each has an implemented managed-Page path or a guarded publisher path. Remove any permission from a future request if the submitted build no longer uses it. Meta's endpoint requirements can change; verify the exact app type, API version, use case, and access level in the Meta dashboard before submission. The Page Feed documentation lists Page access token, `pages_manage_posts`, `pages_read_engagement`, and `pages_show_list` for publishing when the user has `CREATE_CONTENT` task. [Meta Page Feed publishing requirements](https://developers.facebook.com/docs/graph-api/reference/page/feed/)

## Reviewer flow: current build

This is a **preparation checklist**, not a claim that the reviewer can currently complete every flow.

1. Open the public HTTPS frontend and sign in with a Content Hunter reviewer account supplied through Meta's secure review channel. Content Hunter application sign-in is separate from Facebook OAuth.
2. Open Facebook settings. Start Facebook OAuth and grant only the permissions being reviewed. Show the granted/not-granted state returned by Meta.
3. Show the Pages returned by Meta, selected Page, connection status, and the Page tasks reported for that account. The app must explain missing permission, missing Page, expired token, or missing task without presenting the Page as connected.
4. Show that a managed-Page source is linked only after the matching Page is returned and its official feed read succeeds. Do not demonstrate scraping, Groups, or an external Page as if enabled.
5. Show a source post as reference material, create/edit original copy, display image-rights status, submit for human review, and show the approval history. AI drafting is disabled by default and requires per-request consent to external processing; include it only when the review environment is configured and policy disclosures have been approved.
6. Do not claim publishing works in the current default configuration. Before a future `pages_manage_posts` review, an operator must enable the flag only in a dedicated test environment after verifying credentials and scopes, and explicitly authorize a test Page and test post. The recording must show human approval, user confirmation, the queued state, Meta's returned post ID, and final history/readback. A `202` response by itself is not success.
7. Do not show a PPCA external-Page segment until Meta has approved the required feature and the implemented workflow is available in the exact candidate build.

Meta asks for reproducible, step-by-step English instructions and screen recordings for each requested permission/feature. A reviewer should be able to reproduce the recording; remove unimplemented permissions instead of showing a simulated success. [Meta App Review introduction](https://developers.facebook.com/docs/resp-plat-initiatives/app-review/introduction/), [review instructions FAQ](https://developers.facebook.com/docs/apps/review/faqs/%23graph-api-3-0/), [screen recording guidance](https://developers.facebook.com/docs/app-review/submission-guide/screen-recordings)

## Screen-recording checklist for a future verified candidate

- Record in English UI where possible; include captions for any unclear Page/task or permission status.
- Show the full Content Hunter login, then the separate Facebook OAuth consent and redirect back.
- Show the actual granted permissions, Page selection, Page task, and a successful status recheck.
- Show the specific feature that uses each submitted permission; do not use Graph API Explorer output as a substitute for the product flow.
- For publishing, use only an explicitly authorized test Page and test media. Show content editing, human approval, final confirmation, queued response, worker completion, returned Facebook Post ID, and Page readback. If any stage is unavailable, do not submit the publishing permission or claim the demo proves it.
- Keep external Page/PPCA recording omitted until approval and implementation. Do not present a mock, disabled control, or manually inserted response as live data.
- Keep passwords and tokens out of video overlays and repository files; provide credentials only through Meta's designated secure review fields.

## Submission blockers

- Real authorized test-account verification of OAuth, actual scope grants, `CREATE_CONTENT`/`MANAGE` task enforcement, token expiry/revocation, text/photo publishing, and history/readback.
- Publishing is disabled in default and deployment manifests; no safe test environment with operator-approved credentials was available.
- No publicly verified Privacy Policy, Terms, support page/contact, account deletion flow, or signed Meta data-deletion callback. Meta's app setup asks for a privacy policy and data-deletion URL/callback; legal text and the deletion behavior must be supplied/reviewed by the operator and tested before submission. [Meta data deletion overview](https://developers.facebook.com/docs/facebook-login/changelog/)
- PPCA capability lifecycle/registry, external Page workflow and reviewer UI are missing. Keep `META_PUBLIC_PAGE_ACCESS_ENABLED=false` and do not claim PPCA approval.
- Production domain, Meta App Dashboard settings, app mode, advanced access, business verification, and deployed commit were not inspected.


## Phase 3 lifecycle and legal readiness update

- `POST /api/auth/logout-all` now revokes previously issued JWTs by advancing a per-user session version. Admins can lock other users (which also revokes their tokens), and `/api/auth/activity` is scoped to the authenticated user. These changes depend on the unapplied `20261210_account_sessions` migration and are not production-verified. Inactive accounts are rejected by the existing authentication dependency.
- Password recovery and permanent account/data deletion are not implemented. No deletion callback is exposed, and no data was deleted.
- Privacy Policy, Terms of Service, support contact/page, and data-deletion URL still require owner-supplied legal text, operating contact details, a public HTTPS origin, and an implemented/tested deletion workflow. This repository does not claim these are complete or publicly available.
- Meta permissions, publishing and PPCA remain unverified and disabled. This addendum is not evidence of Meta approval or App Review readiness.


## Phase 4 readiness update

- The automation console and backend emergency stop are implemented in source. Its migration is unexecuted; treat the candidate as unverified. The stop blocks new publishing admissions but cannot recall requests already admitted/sent. Human approval remains required.
- Password recovery code uses a one-time expiring token and SMTP STARTTLS, but returns unavailable until an operator configures an email provider. No message was sent. This does not complete account deletion or Meta data deletion.
- Account/data deletion design: authenticate the account holder and confirm by one-time email; disable the account and advance its session version; offer an operator-defined cancellation/retention window; enumerate records by owner; delete or anonymize only under an approved retention schedule; remove encrypted Meta credentials and record minimal non-content audit metadata. A future Meta callback must verify Meta's signed request, map the app-scoped Meta user to the same deletion service, persist a tracking request before acknowledging, and report completion only after deletion is verified. This workflow is not implemented and no callback endpoint is exposed.
- No legal contact, retention periods, deletion authority, privacy policy, terms, or public support/data-deletion URLs were supplied. These remain operator/legal blockers; this document is not legal approval or evidence of Meta approval.
- The parsed `TEST_DATABASE_URL` has a `_test` name, but the read-only connection check failed and reset acknowledgement is unset; no migration or integration test ran. No Meta call or publication was performed.


## Phase 5 verification classification

- PASS (local source/mock): emergency-stop fail-closed helper, confirmation UI, password-token digest helper and SMTP-unconfigured behavior.
- BLOCKED: PostgreSQL migration/schema verification and DB-backed auth/owner/approval/automation checks. The dedicated test target could not be reached read-only; reset acknowledgement is absent.
- NOT TESTED: live Meta permissions, token expiry/revocation against Meta, Page publishing, SMTP delivery, public legal URLs and deletion callback.
- No permission approval is claimed. Meta flags remain disabled and no external API request or post was made.
