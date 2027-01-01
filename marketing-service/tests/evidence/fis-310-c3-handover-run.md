# FIS-310 C3: handover run through the real CLI (evidence only)

## 1. Header

- Purpose: run the ads-learning flow through the real `battuta-project` CLI on a fake project in a temporary HOME and vault, fill the learning file the CLI created, and save two briefs as text only. Evidence only.
- Model: claude-haiku-5-5 (Haiku 5.5). Assignment afded5b1 (worker-4).
- Branch and commit: agent/fis-310-learning at f40857b before this commit (worktree `/home/opc/.battuta/projects/battuta/worktrees/fis-310-learning`, fast-forwarded from feabbe4).
- Scope: fake project `fakeatlas`; temporary HOME and vault; fake Google client only; no real token; no Google call; no spend; no Herald job; no mail; not sent.
- Outcome: all three real CLI steps exited 0. The learning file was created by `ads learning new` and then filled by editing that file. The earlier blocked, hand-written run is kept in section 10, marked superseded.

## 2. Setup

- Temporary HOME: `/tmp/fis310-c3-run/home`. Temporary vault: `/tmp/fis310-c3-run/vault`. Obsidian folder bound: `Projects/Fake`.
- Outputs: `/tmp/fis310-c3-run/out/`. Learning file: `/tmp/fis310-c3-run/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md`. Briefs: `/tmp/fis310-c3-run/briefs/`.
- CLI source: the worktree's `project-context-cli`, run with `uv run --project`. The installed `/home/opc/.local/bin/battuta-project` has no `ads` group, so it was not used.
- Token: the shell had a `LINEAR_API_TOKEN` set. Every battuta command was run with `env ... LINEAR_API_TOKEN=test-token` for that command only, with the literal test value, as CoS allowed (223c2c1e027a). The real value was not read or printed. The CLI code path for these commands makes no Linear call: `init` without `--linear` or `--github` does no network I/O, and `ads learning list` and `new` use the vault and the template only (`project-context-cli/src/battuta_project/learnings.py`). No command reached Linear or any external host.
- Google: the fake client only (`FakeGoogleAds`, via `marketing-service/tests/fakes.py`). `GOOGLE_APPLICATION_CREDENTIALS` and `BATTUTA_MARKETING_SIGN_UP_COUNT_URL` were unset for every command.

## 3. Commands, exit codes and output paths

Common prefix for each battuta command (shown once; `<wt>` = the worktree path):

`cd <wt>/project-context-cli && env -u GOOGLE_APPLICATION_CREDENTIALS -u BATTUTA_MARKETING_SIGN_UP_COUNT_URL LINEAR_API_TOKEN=test-token HOME=/tmp/fis310-c3-run/home OBSIDIAN_FOLDER=/tmp/fis310-c3-run/vault UV_CACHE_DIR=/home/opc/.cache/uv uv run --project . <command>`

| Step | Command (after the prefix)                                                       | Exit | Output file                         |
| ---- | -------------------------------------------------------------------------------- | ---- | ----------------------------------- |
| (a)  | `battuta-project init fakeatlas --obsidian Projects/Fake`                        | 0    | `/tmp/fis310-c3-run/out/a-init.txt` |
| (b)  | `battuta-project ads learning list fakeatlas`                                    | 0    | `/tmp/fis310-c3-run/out/b-list.txt` |
| (c)  | `battuta-project ads learning new fakeatlas --start 2026-12-01 --end 2026-12-14` | 0    | `/tmp/fis310-c3-run/out/c-new.txt`  |

Verbatim output:

(a) `init`, exit 0:

```
Initialized project: fakeatlas
- Root: ~/.battuta/projects/fakeatlas
- Code: ~/.battuta/projects/fakeatlas/code
- Config: ~/.battuta/projects/fakeatlas/project.yaml

Next: battuta-project explain -- fakeatlas
Bound Obsidian folder for project: fakeatlas
Path: /tmp/fis310-c3-run/vault/Projects/Fake
```

(b) `ads learning list`, exit 0:

```
No learnings for project: fakeatlas
```

(c) `ads learning new`, exit 0:

```
Created learning file: /tmp/fis310-c3-run/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md
Fill in each section from the figures read for this test and from the research. Write a figure that cannot be read as "missing: <reason>"; never guess a figure. Leave the owner's decision empty.
```

No refusal occurred. The token gate was passed with the literal `test-token` only.

## 4. Fake figures (fake Google client, seeded)

- Seed: `/tmp/fis310-c3-run/driver/fake_seeded_call.py` (a test driver in `/tmp`, not in the repo). It runs the marketing CLI's `call` against `FakeGoogleAds`, with one FAKE metric row for campaign 1001 (`cost_micros` 123,450,000; `clicks` 310). State: `/tmp/fis310-c3-run/fake_state.json`. The fake readings are labelled FAKE throughout.
- Each read: `cd marketing-service && env -u LINEAR_API_TOKEN -u GOOGLE_APPLICATION_CREDENTIALS -u BATTUTA_MARKETING_SIGN_UP_COUNT_URL MS_TESTS=<ms>/tests FAKE_SEED_METRICS=1 FAKE_GOOGLE_STATE=... FAKE_AUDIT_LOG=... HOME=/tmp/fis310-c3-run/home uv run --project . python /tmp/fis310-c3-run/driver/fake_seeded_call.py call <tool>` with JSON on stdin.

| Tool                | Exit | Output file                                         | Result                                                                                                                         |
| ------------------- | ---- | --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `ads_spend`         | 0    | `/tmp/fis310-c3-run/out/fake-ads-spend.txt`         | FAKE: campaign 1001 spend 123.45, clicks 310; total spend 123.45, total clicks 310                                             |
| `ads_test_result`   | 0    | `/tmp/fis310-c3-run/out/fake-ads-test-result.txt`   | UNREADABLE: `read_error` ValueError, "No verdict: Google did not return the campaign's figures." Not investigated; not a pass. |
| `ads_sign_up_count` | 0    | `/tmp/fis310-c3-run/out/fake-ads-sign-up-count.txt` | Sign-ups NOT_CONFIGURED (`BATTUTA_MARKETING_SIGN_UP_COUNT_URL` not set); Google-recorded conversions 0.0, not used as sign-ups |

## 5. Learning file (CLI-created, then filled)

Path: `/tmp/fis310-c3-run/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md`. Created by step (c). Filled by editing the file the CLI created, section by section. Headings and template text are unchanged. Final content, verbatim:

```markdown
# Google Ads learning: fakeatlas, 2026-12-01 to 2026-12-14

Fill in each section from the figures read for this test and from the research. Figures are dated snapshots; Google Ads stays the only live source. A figure that cannot be read is written as "missing: <reason>". Never guess a figure.

## Test

- Project: fakeatlas
- Dates: 2026-12-01 to 2026-12-14
- What we tried: FAKE test only (FIS-310 C3). No ad change was made or tested; this run reads fake figures to check the learning flow.

## Results

- Spend: 123.45 (FAKE reading: seeded through the fake Google client, not Google Ads data)
- Clicks: 310 (FAKE reading: seeded through the fake Google client, not Google Ads data)
- Sign-ups: missing: BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set, so the landing page's sign-up count was not read
- Sign-up rate: missing: no landing page sign-up count to divide by clicks
- Time read (when the figures were read): 2027-01-01 (fake test run)

## What we learned

For each finding, say how sure we are (high, medium or low) and why.

- FAKE: spend 123.45 and 310 clicks are seeded test values, so nothing is learned about the real campaign. Confidence: low. Why: the figures are fake and there is no sign-up count.

## Market changes

Each change, with its source link.

missing: research not run in this fake test

## Suggestions

One or two suggestions. Each one is a change the owner can answer yes or no to.

- Yes or no: before any real decision, re-run this learning file from live Google Ads readings and the landing page sign-up count?

## Owner's decision

Filled in afterwards, from the owner's reply. Leave it empty until then.
```

Check of the file against the reads (section 4): Spend 123.45 and Clicks 310 match the `ads_spend` totals; Sign-ups and Sign-up rate are missing, matching NOT_CONFIGURED; the Time read is 2027-01-01.

## 6. Briefs (text only, not sent)

No `report_execution_result`, `ask_manager` or other mail was sent. Nothing was sent to Manager or CoS. Both briefs are saved in `/tmp/fis310-c3-run/briefs/`.

Brief 1, marketer to Manager: `/tmp/fis310-c3-run/briefs/brief-1-marketer-to-manager.txt`

```
Brief 1: marketer to Manager (text only, NOT SENT)

Summary: fakeatlas, window 2026-12-01 to 2026-12-14. FAKE test figures, seeded through the fake Google client (not Google Ads data): spend 123.45, clicks 310. Sign-ups and sign-up rate are missing (BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set). ads_test_result gave no verdict (UNREADABLE, read_error ValueError). No judgment is made on this fake test.
Suggestion for the owner (yes or no): before any real decision, re-run this learning file from live Google Ads readings and the landing page sign-up count.
Missing: sign-ups and rate (URL not set); market research (not run); keyword ideas (not read).
File: /tmp/fis310-c3-run/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md
```

Brief 2, Manager to CoS after checking the figures: `/tmp/fis310-c3-run/briefs/brief-2-manager-to-cos.txt`

```
Brief 2: Manager to CoS, after checking the figures (text only, NOT SENT)

Summary: fakeatlas, 2026-12-01 to 2026-12-14, fake test run (FAKE figures, not Google Ads data).
Figure check: spend 123.45 and clicks 310 match the file's Results lines and the ads_spend total (out/fake-ads-spend.txt). Sign-ups and sign-up rate are missing, matching NOT_CONFIGURED. ads_test_result returned no verdict (read_error ValueError), so no verdict is claimed.
Judgment: none. The fake figures support no finding about the real campaign.
Suggestion for the owner (yes or no): re-run with live readings and the sign-up count before any real decision.
File: /tmp/fis310-c3-run/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md
```

## 7. Limits and findings

- Fake readings only. Spend and clicks are seeded fake values, not Google Ads data, and the learning file says so. No finding is drawn about any real campaign.
- `ads_test_result` returned UNREADABLE with a ValueError on the fake path. Its cause was not investigated and no code was changed.
- Sign-ups and sign-up rate are missing: `BATTUTA_MARKETING_SIGN_UP_COUNT_URL` is not set.
- Market research and keyword ideas were not run. `ads_keyword_ideas` was not called.
- Not done: no real token, no Google call, no spend, no Herald job, no mail, no merge, no release.
- The shell's own `LINEAR_API_TOKEN` was not used by any battuta command in this run; each command set `test-token` explicitly.
- `uv run` created `project-context-cli/.venv` in the worktree (git-ignored).

## 8. Stops and refusals

None. No command refused, and no command tried to reach Linear or an external host.

## 9. Superseded

Section 10 is the earlier, blocked, hand-written run from commit 7949a3b. It is SUPERSEDED by sections 1 to 8 of this file. Its hand-written learning file and briefs are not evidence of the real CLI path.

## 10. SUPERSEDED: earlier blocked, hand-written run (kept for history)

# FIS-310 C3: handover run (evidence only), partially blocked

## 1. Header

- Purpose: run the ads-learning flow end to end on a fake project and a temporary vault, then save the handover briefs. Evidence only.
- Model: claude-haiku-5-5 (Haiku 5.5).
- Commit: feabbe4 (git worktree `fis-310-evidence-b0555654`).
- Scope: fake project and temporary vault; fake Google client only; no real mail; no Herald job; no Google spend; no credentials.
- Outcome: the real CLI path is blocked. `battuta-project` refuses every command, including `ads learning list` and `ads learning new`, unless `LINEAR_API_TOKEN` is set, and no token was supplied. So the fake project was not created and the learning file was NOT created by the CLI. Under the Manager's later instruction (fake-client tools only, no real CLI, no live service), the learning file was hand-written from the packaged template into the temporary vault (section 6). The briefs (sections 7 and 8) were saved as text only and nothing was sent. The fake marketing reads (step 2) ran, because they do not use `battuta-project`.
- Manager instructions applied for the rest of the run: `ads_keyword_ideas` was not called in this run and is not to be called again in this or any run; the tool was not fixed; only fake-client tools were used after the instruction arrived.

## 2. Setup

- Fake project: `fakeatlas`. NOT created: `init` stopped at the token gate (see section 5).
- Temporary vault: `/tmp/fis310-c3/vault` (created). Obsidian folder intended: `Projects/Fake`. Not bound by the CLI. Folder `Projects/Fake/Ads learnings` created by hand for the hand-written learning file.
- Temporary HOME: `/tmp/fis310-c3/home` (created, empty).
- Fake state file: `/tmp/fis310-c3/state.json`, seeded with one fake campaign, written by hand (no real data):
  `{"campaigns": [{"id": 1001, "name": "FAKE Atlas test A", "status": "ENABLED", "start_date_time": "2026-12-01 00:00:00", "end_date_time": "2026-12-14 23:59:59", "budget": "customers/1234567890/campaignBudgets/1001", "total_amount_micros": 100000000, "bidding_strategy_type": "UNSPECIFIED", "cpc_bid_ceiling_micros": 0, "location_option": "UNSPECIFIED"}], "runs": []}`
- Fake audit log: `/tmp/fis310-c3/audit.log` (not created; no write calls were made).
- `GOOGLE_APPLICATION_CREDENTIALS` and `BATTUTA_MARKETING_SIGN_UP_COUNT_URL` were unset for every command. `LINEAR_API_TOKEN` was unset for every command (see the refused attempt below).
- Worktree: `/home/opc/.battuta/projects/battuta/worktrees/fis-310-evidence-b0555654`.

Commands run (verbatim, no secret values; `<wt>` is the worktree path above). Items 2 to 4 ran before the Manager's instruction; item 6 was the last real-CLI call.

1. `mkdir -p /tmp/fis310-c3/home /tmp/fis310-c3/vault`
2. Refused attempt: a first `init` command set `LINEAR_API_TOKEN` to a placeholder. worker-3 declined the placeholder under the no-credential rule then in force. No hook or permission rule refused it. It did not run and was not re-run with any value.
3. `cd <wt> && env -u LINEAR_API_TOKEN HOME=/tmp/fis310-c3/home OBSIDIAN_FOLDER=/tmp/fis310-c3/vault UV_CACHE_DIR=/home/opc/.cache/uv uv run --project <wt>/project-context-cli battuta-project init fakeatlas --obsidian Projects/Fake`
   Result: uv created `project-context-cli/.venv` in the worktree (git-ignored) and built the package, then `Error: LINEAR_API_TOKEN is required to use battuta-project; set it in the session environment.` Exit 1.
4. Step 1 list (below, section 3): `env -u LINEAR_API_TOKEN HOME=/tmp/fis310-c3/home OBSIDIAN_FOLDER=/tmp/fis310-c3/vault UV_CACHE_DIR=/home/opc/.cache/uv uv run --project <wt>/project-context-cli battuta-project ads learning list fakeatlas` → same token error, exit 1.
5. Fake reads, each as `printf "%s" '<JSON>' | env -u LINEAR_API_TOKEN -u GOOGLE_APPLICATION_CREDENTIALS -u BATTUTA_MARKETING_SIGN_UP_COUNT_URL HOME=/tmp/fis310-c3/home FAKE_GOOGLE_STATE=/tmp/fis310-c3/state.json FAKE_AUDIT_LOG=/tmp/fis310-c3/audit.log UV_CACHE_DIR=/home/opc/.cache/uv uv run --project marketing-service python marketing-service/tests/cli_with_fake_google.py call "<tool>"` (section 4). The three reads ran in order, one at a time.
6. Step 4 command, run to confirm the gate: `cd <wt> && env -u LINEAR_API_TOKEN HOME=/tmp/fis310-c3/home OBSIDIAN_FOLDER=/tmp/fis310-c3/vault UV_CACHE_DIR=/home/opc/.cache/uv uv run --project <wt>/project-context-cli battuta-project ads learning new fakeatlas --start 2026-12-01 --end 2026-12-14` → same token error, exit 1. Afterwards the vault and HOME were still empty.
7. After the Manager's instruction (fake-client and file tools only): `mkdir -p "/tmp/fis310-c3/vault/Projects/Fake/Ads learnings"`; the learning file was written by hand (section 6); then checks on that file: a grep of its figure lines against the fake reads, a regex check of its file name, and a heading check. No real CLI, no live service, no `ads_keyword_ideas`.

## 3. Step 1: `battuta-project ads learning list fakeatlas` (verbatim)

```
Error: LINEAR_API_TOKEN is required to use battuta-project; set it in the session environment.
```

No list was printed. The expected empty list was NOT observed. Step 1 is blocked on the real CLI.

## 4. Fake figures read (marketing tools, fake Google client only)

Each read used the fake state file above. Date read: 2027-01-01 (session clock, GMT).

| Tool                | Argument JSON                                                                                | Figure                                                                                                                                                                                                                                                                         | Date read  |
| ------------------- | -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------- |
| `ads_spend`         | `{"customer_id":"1234567890","date_range_start":"2026-12-01","date_range_end":"2026-12-14"}` | Campaign 1001: spend 0.0, clicks 0. Total spend 0.0, total clicks 0. **Fake artefact, not a measured figure:** the wrapper seeds campaigns but no metric rows, so every window reads zero.                                                                                     | 2027-01-01 |
| `ads_test_result`   | `{"customer_id":"1234567890","campaign_id":"1001"}`                                          | Verdict UNREADABLE. Clicks 0 (same artefact). Rate: `missing: landing page sign-up count not read; BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set`.                                                                                                                            | 2027-01-01 |
| `ads_sign_up_count` | `{"customer_id":"1234567890","date_range_start":"2026-12-01","date_range_end":"2026-12-14"}` | Google-recorded conversions 0.0 (recorded for reference only; never used as sign-ups). Sign-ups: `missing: BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set, so the landing page's sign-up count was not read` (status NOT_CONFIGURED; window "all time", no start date passed). | 2027-01-01 |

Mapping to the learning template (as written in section 6):

- Spend: 0.0 (fake artefact, not a measured figure).
- Clicks: 0 (fake artefact, not a measured figure).
- Sign-ups: missing: BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set.
- Sign-up rate: missing: no landing page sign-up count.
- Time read: 2027-01-01.

## 5. Stops and blockers

- **BLOCKER 1: `LINEAR_API_TOKEN` gate (real CLI).** `battuta-project` checks for `LINEAR_API_TOKEN` at group level for every command except the `checklist` group (`project-context-cli/src/battuta_project/cli.py`, `_TokenGroup`). The check is a presence check. It blocks `init` (step 0), `ads learning list` (step 1) and `ads learning new` (step 4). The token was not supplied, not read and not used. worker-3 declined a placeholder LINEAR_API_TOKEN under the no-credential rule then in force; no hook or permission rule refused it, so it was not used. Because the gate sits on the whole group, there is no CLI route around it. I did not call `learnings.create` or any other battuta-project function directly, and I did not fix or bypass the gate.
- **Hand-written learning file (deviation from the CLI path).** Under the Manager's later instruction, the learning file was written by hand from the packaged template (`project-context-cli/src/battuta_project/templates/ads_learning.md.j2`) into the temporary vault, at the path `ads learning new` would use. No CLI created it, so the CLI's "created" message and its stdout were never produced. It is fake, temporary and outside the repo. Whether a hand-written file counts as evidence is for the Manager to decide.
- **HARD STOP check, per read (no trigger):**
  - `ads_spend`: one fake `search` call recorded in the state file. No error. No credential lookup seen. No REST call. No real Google call. No audit-log write.
  - `ads_test_result`: two fake `search` calls recorded (campaign status, then metrics). The landing-page read returned NOT_CONFIGURED, so no HTTP request was made. No credential lookup seen. No REST call. No real Google call.
  - `ads_sign_up_count`: one fake `search` call recorded. The landing-page read returned NOT_CONFIGURED, so no HTTP request. No credential lookup seen. No REST call. No real Google call.
  - The credential provider is reached only from the real client factory, which the fake replaces. The output alone cannot prove that no lookup happened; the evidence is the recorded fake calls and the absence of errors.
- **Keyword ideas gap.** `ads_keyword_ideas` was not called in this run, and under the Manager's instruction it is not to be called again, in this or any run. So keyword ideas are missing from this evidence. They come only from public web search, which did not run in this C3 handover, so the gap is recorded as missing in the learning file's market section and in the briefs.
- Not called, by design: `ads_keyword_ideas`, `ads_add_keywords`, and any tool with `owner_confirmed` true.
- The fake state file's `runs` field records the three reads as `search` calls only.

## 6. Learning file (hand-written, not CLI-created)

Path: `/tmp/fis310-c3/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md`. Fake and temporary. The file name matches the CLI's pattern. The text below is copied verbatim from the file.

```markdown
# Google Ads learning: fakeatlas, 2026-12-01 to 2026-12-14

Fill in each section from the figures read for this test and from the research. Figures are dated snapshots; Google Ads stays the only live source. A figure that cannot be read is written as "missing: <reason>". Never guess a figure.

## Test

- Project: fakeatlas
- Dates: 2026-12-01 to 2026-12-14
- What we tried: missing: no ad change was described for this fake-reading run

## Results

- Spend: 0.0 (fake read, 2027-01-01; a fake artefact, not a measured figure: the fake seeds no metric rows)
- Clicks: 0 (fake read, 2027-01-01; same artefact)
- Sign-ups: missing: BATTUTA_MARKETING_SIGN_UP_COUNT_URL is not set, so the landing page's sign-up count was not read
- Sign-up rate: missing: no landing page sign-up count
- Time read (when the figures were read): 2027-01-01 (session clock, GMT)

## What we learned

missing: no finding; the spend and clicks are fake zeros and the sign-up count was not read, so nothing can be judged from these figures

## Market changes

missing: research not run in the C3 handover (fake-reading run). Keyword ideas were not read either: ads_keyword_ideas was not called in this run, and keyword ideas come only from public web search, which did not run.

## Suggestions

- Yes or no: set BATTUTA_MARKETING_SIGN_UP_COUNT_URL and re-read the sign-up count before judging this test?

## Owner's decision
```

Checks on the file (fake reads only): its Spend (0.0) and Clicks (0) lines match the `ads_spend` totals; its Sign-ups and Sign-up rate lines match the NOT_CONFIGURED status of `ads_sign_up_count` and `ads_test_result`; its Time read is 2027-01-01; the six section headings match the template's headings; the file name matches the CLI's date pattern.

## 7. Brief 1: marketer to Manager (saved, not sent)

Summary: the marketer's brief to Manager. Nothing was sent: no `report_execution_result` or `ask_manager` call was made.

Exact text:

```
Project: fakeatlas. Window: 2026-12-01 to 2026-12-14.
Result: no judgment yet. The fake reads show zero spend and zero clicks (the fake seeds no metric rows, so these are not measured figures), and the landing page's sign-up count is not configured, so there is no sign-up rate.
Main suggestion: yes or no, set BATTUTA_MARKETING_SIGN_UP_COUNT_URL and re-read the sign-up count before judging this test.
Missing: sign-ups and sign-up rate (URL not set); market research not run (fake-reading run); keyword ideas not read (ads_keyword_ideas not called; keyword ideas come only from public web search, which did not run).
Job: the target_role is set at job creation, and the job stays disabled until the owner's yes.
File: /tmp/fis310-c3/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md (hand-written from the template; not created by battuta-project).
```

## 8. Brief 2: Manager to CoS (saved, not sent)

Summary: Manager's checked version of Brief 1. Its figures were checked against the file (section 6): Spend 0.0 and Clicks 0 match the file's lines, and Sign-ups and Sign-up rate are missing as the file says. Nothing was sent.

Exact text:

```
Checked against the file: fakeatlas, 2026-12-01 to 2026-12-14. Figures as read on 2027-01-01 from the fake client: spend 0.0, clicks 0 (fake artefact, not measured); sign-ups missing (BATTUTA_MARKETING_SIGN_UP_COUNT_URL not set); sign-up rate missing. No judgment: the figures do not support a finding. Suggestion (yes or no for the owner): set the sign-up URL and re-read before judging. Keyword ideas and market research are missing (not run). File: /tmp/fis310-c3/vault/Projects/Fake/Ads learnings/2026-12-01_to_2026-12-14.md (hand-written, fake, temporary). Job stays disabled until the owner's yes.
```

## 9. Limitations

- Not run through the real CLI: step 0 project init (blocked by the token gate), step 1 list (blocked), step 4 learning file (CLI blocked; the file was written by hand instead, section 6).
- Not run: step 3 research (by design; the market section reads `missing: research not run in the C3 handover (fake-reading run)`), step 5 brief sending (by design: saved as text only), the drill run, and any real mail.
- Keyword ideas: `ads_keyword_ideas` was not called and is not to be called in this or any run. Keyword ideas come only from public web search, which did not run, so that gap is recorded as missing.
- The fake returns zero spend and clicks for every window. The wrapper seeds only campaigns, so metric rows are never present. The reads prove the wiring and the missing-figure paths, not any learning. Fixing this needs a change to the fake or wrapper; per the Manager's instruction the tool was not fixed, and nothing was changed.
- The landing-page sign-up count was not exercised: its URL variable was unset, so it returned NOT_CONFIGURED.
- The learning file is hand-written, not CLI output. The CLI's created message and its path check were not exercised.
- `uv run` created `project-context-cli/.venv` in the worktree. It is git-ignored and was left in place.
- Not verified: the HARD STOP result is inferred from the fake's recorded calls and the absence of errors, not from instrumenting the credential provider.
- Not verified: the ads-learning skill's upload fallback, since no upload was attempted.
- Not verified: the briefs were not sent, and the Manager and CoS were not contacted.
