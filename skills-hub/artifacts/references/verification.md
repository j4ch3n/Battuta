# Verify separate claims separately

- **Evidence:** inspect sources and recalculate important numbers. Keep uncertainty,
  competing explanations and limitations visible beside claims.
- **Understanding:** can the reader state the question, takeaway, mechanism and
  what would change the conclusion? Remove disconnected sections or add transitions.
- **Visual:** inspect actual phone/desktop renders, every slide, overflow, contrast,
  reading order, labels, fonts and print behavior. Source/DOM checks alone are not
  a visual pass. Report unavailable browser checks explicitly.
- **Behavior:** exercise controls, resets, backward/forward replay, multiple mounts,
  keyboard access, reduced motion, invalid/missing data and failed CDN loads.
  A model response or mock does not prove a real CDN integration works.
- **Backend (private apps):** in `preview` before publishing, and through the
  private link (`artifact.url`) in a browser signed in to Access after publishing,
  save a change, close the artifact, reopen it in a fresh browser session and
  confirm the saved value shows. Save again and confirm the next visit shows the
  update. Confirm the backend tests passed in `build`. The local URL serves only the
  front end, so it cannot check the backend; see [private app](private-app.md).
  Do not test shared gateways; see [gateways](gateways.md).
- **Sharing:** inspect `show` and the exact runtime allowlist. Keep private notes,
  map companions and notices private. Check intended images/modules/styles, not
  just HTML. Publication needs authority, not merely a ready draft.

Return the draft path, narrative/source decisions, checks and blockers to Manager.
After authorized publication inspect returned status/revision and check delivery as
the [publish contract](commands.md) describes.
Published edits are live; recheck the changed version, not an older render.
