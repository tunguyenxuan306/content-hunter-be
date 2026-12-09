# Meta PPCA Review Preparation

**Submission status: draft only.** Content Hunter does not currently have a complete PPCA lifecycle or verified production access to Pages outside the connected user's managed Pages. `META_PUBLIC_PAGE_ACCESS_ENABLED` must remain false until Meta approves the feature and the implementation has been completed and verified. This document is preparation material, not a claim of approval or readiness to submit.

## What Content Hunter does

Content Hunter is a content workflow for teams that manage Facebook Pages. Users connect Meta through Facebook Login, select a Page returned by Meta, review authorized Page content, analyze text and engagement, prepare original drafts, and schedule approved content for that selected Page. Publishing occurs through the official Graph API and only for a Page the connected account is authorized to manage.

The proposed PPCA use case is separately limited to analyzing and displaying public posts and engagement from external Facebook Pages so a user can compare themes and content performance in the Content Hunter workspace. It does not publish to those external Pages, scrape Facebook, collect data with browser cookies, or automatically copy external text, images, or videos into a new post. Meta describes analysis/display of public Page posts and engagement as an allowed PPCA use. The external-Page implementation and its reviewer workflow remain incomplete in this codebase.

## Permission and feature explanations

Request only the permissions/features that are implemented, necessary for the submitted app, and shown in the recording. Verify the current endpoint requirements and access levels in Meta's dashboard before submitting.

| Permission or feature | Why the application requests it | Reviewer action to demonstrate |
| --- | --- | --- |
| `pages_show_list` | Discover the Pages returned to the signed-in user and let that user select an authorized destination. | Connect Facebook, grant the permission, and show only Pages returned by Meta in the Page selector. |
| `pages_read_engagement` | Required by the configured Page Feed publishing flow in the current Graph API documentation; also used for authorized Page reading/engagement data. | Show the selected managed Page and the authorized content/engagement view that uses this permission. |
| `pages_manage_posts` | Publish a user-approved post to the selected Page through the official Page Feed or Photos endpoint. | Create a post, review it, explicitly confirm publishing, and show the confirmed Post ID/result. |
| `pages_read_user_content` | Read user-generated content on a Page where the signed-in user has the required Page access. It is requested for the authorized Page collection path. | Show the relevant managed Page content view. Do not claim this permission grants access to unrelated Pages. |
| Page Public Content Access (PPCA) | Separate feature request for analyzing/displaying public data from Pages the app user does not manage. It is not a publishing permission. | Only after implementation and approval, show the exact external-Page lookup/read, displayed post/engagement analysis, and source controls. |

The Page Feed endpoint's current requirements list a Page access token, `pages_manage_posts`, `pages_read_engagement`, and `pages_show_list` for a person with the `CREATE_CONTENT` task. Meta may change requirements by API version, endpoint, app type, or access level. `pages_read_user_content` is requested for authorized reading; it is not treated as a replacement for PPCA.

## Reviewer access and test instructions

Before submitting, deploy the exact production candidate to a public HTTPS URL, verify that the Facebook Login redirect URI matches exactly, and make the app available to the reviewer account through Meta's supported test roles. Create the test user/Page in Meta's developer tools; do not create a fake personal account. Add app login credentials and Page/test data only in the App Review verification form or the secure channel Meta provides. Never put passwords, access tokens, or reviewer secrets in this repository, a video overlay, or a ZIP.

Suggested reviewer steps once the PPCA feature is implemented:

1. Open the submitted HTTPS app URL and sign in using the supplied Content Hunter test account.
2. Open **Facebook Page settings** and use the Facebook Login button to connect the supplied Meta test user. Grant only the permissions being reviewed.
3. Open **Sources** and add or choose the specific public Page used in the review scenario. Show the app's explanation of why that source is needed and the resulting connection/authorization state.
4. Run the supported official-API collection action. Show the returned public post text, publication time, and any engagement fields the app actually receives. Show the related keyword/topic or content analysis and its source attribution.
5. Show how to pause/remove the source and where a user can request deletion of data associated with their account. Complete and verify the account/data deletion workflow before supplying this step; it is not asserted as complete by this draft.
6. Separately, if `pages_manage_posts` is also under review, demonstrate publishing on the test Page the user manages. Compose a clearly labeled review post, show its preview and confirmation, then show the actual Page post and the Graph API Post ID. Do not publish to a third-party Page.

If a reviewer cannot access a function or source, report that limitation in the verification instructions. Do not use a screenshot, mock response, or seed record as evidence of a successful Graph API read or publish.

## Screen-recording script (draft)

Record the final approved build in English where possible, at a readable resolution. Start logged out and capture the complete login and Meta authorization flows. Use a Meta test user and a Page set up for App Review; keep tokens, passwords, unrelated Page data, and personal information out of frame. Add short captions that name the permission/feature in use.

1. **0:00–0:20 — App login:** show the logged-out Content Hunter screen and sign in with the reviewer test account.
2. **0:20–0:50 — Meta authorization:** open Facebook settings, start Facebook Login, show the requested permission grant screen, return to the app, and show the connection status without exposing a token.
3. **0:50–1:15 — Page selection:** show the Pages Meta returned, select the authorized review Page, and show its connection state and Page task.
4. **1:15–1:45 — PPCA workflow (record only after implementation/approval):** add the designated public Page not managed by the test user, explain the analysis use, run the official API read, and show returned posts/engagement, attribution, and resulting analysis. If this workflow is not available, omit this segment and do not submit PPCA as an active capability.
5. **1:45–2:25 — Publishing permission, if requested:** select the managed review Page, create a text post (and a separate image post only if image publishing is part of the request), show the preview and explicit confirmation, then show the successful Meta result, Post ID, and post on Facebook.
6. **2:25–2:45 — Data controls:** show the source pause/removal and verified user-data deletion path. Do not include this segment until those operations work end to end.

Meta asks recordings to show the full login flow, permission grant, and use of the data/feature for every requested permission. Keep the recording factual: a queued request is not a published post, and PPCA pending approval is not live access.

## Readiness blockers before submission

- Implement a persisted PPCA status/capability workflow with safe defaults and explicit enable/disable controls.
- Confirm the supported PPCA endpoint, token type, feature/access level, and permitted use against the current Meta docs and the app's exact app type.
- Finish and test external-Page discovery/read UI using real API access only after approval; keep it blocked beforehand.
- Provide an externally accessible privacy policy, terms, support contact, and verified data-deletion process/callback.
- Use a dedicated Meta reviewer test user and Page, production-like HTTPS deployment, accurate reviewer credentials, and a fresh recording of the final build.
- Complete separate controlled live publishing verification on a Page the operator is authorized to manage. Keep `META_PUBLISHING_ENABLED=false` until its safety gates are met.

## Official references

- [Meta App Review rejection guide — PPCA allowed use and reviewer testing](https://developers.facebook.com/docs/resp-plat-initiatives/appreview/tutorial/rejection-guide/)
- [Meta screen-recording guidance](https://developers.facebook.com/docs/app-review/submission-guide/screen-recordings/)
- [Page Feed Graph API v27.0](https://developers.facebook.com/docs/graph-api/reference/page/feed/)
- [Page account discovery](https://developers.facebook.com/docs/graph-api/reference/user/accounts/)
