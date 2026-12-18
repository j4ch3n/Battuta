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
- **Static page:** check the draft in `preview` before `build` and `publish`. After
  publishing, check through `artifact.local_url`. Never fetch the public URL as a
  publication check.
- **Apps (server functions and saved data):** check in `preview` before publishing.
  After publishing, open a private app through `artifact.url` in a browser signed in
  to Access, or a public app through its public URL. Save a change, reopen the app
  in the same browser and confirm the value shows. Save again and confirm the next
  visit shows the update. Confirm server-function calls work. Data is kept in one
  browser only, so do not expect other browsers or people to see it. The local URL
  serves only the front end and cannot run server functions; see [apps](app.md).
- **Gateways:** do not test shared gateways; see [gateways](gateways.md).
- **Sharing:** inspect `show` and the exact runtime allowlist. Keep private notes,
  map companions and notices private. Check intended images/modules/styles, not
  just HTML. Publication needs authority, not merely a ready draft.

Return the draft path, narrative/source decisions, checks and blockers to Manager.
After authorized publication, inspect the returned status/revision and check
delivery as the static page and app bullets above describe.
Published edits are live; recheck the changed version, not an older render.
