# FIS-310 C3: ads-learning drill is disabled until owner yes; target role Manager (fake drill run)

Scope: a fake run against a throwaway copy of herald-service/drills (made with shutil.copytree into a temp dir, removed after). No Herald job was started, no message was sent, no Google, web or ads tool was used, and no repo file was changed.

## Commands and exit codes

1. `herald-service/.venv/bin/python -m pytest tests/unit/test_example_drills.py -k "learning or disabled" -v -p no:cacheprovider` (cwd herald-service): 2 passed, 58 deselected, **exit 0**. Tests: `test_learning_drill_is_disabled_prompts_manager_and_has_no_run_time_field`, `test_learning_prompt_renders_with_and_without_a_window`.
2. `herald-service/.venv/bin/python -I /tmp/c3-drill-fake/fake_drill_run.py` (script outside the repo; uses `DrillRegistry(copied, uv_bin="true")` on the copy): **exit 0**. Output below, verbatim.

## Output (verbatim)

```
drill_id: ads-learning
default_enabled: False
status: ready
manifest_keys: ['default_enabled', 'description', 'kind', 'params_schema']
params: ['end', 'project', 'start']
recipient_line: ['Recipient: Manager.']
--- rendered for fake project fakeatlas, window 2026-12-01..2026-12-14 ---
Recipient: Manager.

Start one Google Ads learning for fakeatlas. The window is 2026-12-01 to 2026-12-14.

Chain, short form:

1. This prompt goes to Manager from Herald.
2. Check that a test for fakeatlas is live. If none is, stop silently.
3. Create one marketer assignment with the project and the window, naming the ads-learning skill.
4. The marketer writes the learning file, then sends you a short brief and the file location.
5. Check the figures in the file, then send CoS a brief and the file location.
6. CoS reads the file and sends the owner a short summary with a choice for each suggestion.
7. The owner's yes returns through CoS and Manager, quoted exactly.

If a step is blocked or late, tell CoS promptly.
```

## Reading

- default_enabled: False in herald-service/drills/ads-learning/manifest.toml, so the drill is disabled until someone enables it.
- Target role: "Recipient: Manager." in prompt.md; the prompt goes to Manager from Herald, and the owner's yes returns through CoS and Manager.
- No run-time field (time, cron, schedule); params are project, start, end only.

## Limits (stated plainly)

- The code enforces default_enabled = false only. Nothing in the code ties enabling the drill to the owner's yes; that gate is the team rule in the prompt and the AGENTS contract, not a code check. Verified: the test checks the flag value, not an owner approval.
- The owner's yes in the prompt's chain (step 7) is for the learning suggestions, not for turning the drill on. The repo does not show an enable path with an owner-yes check.
- No drill run or handover to Manager was sent. This is a registry and render check on a copy, not an exercised Herald job.
- Earlier file marketing-service/tests/evidence/fis-310-c3-fake-learning-run.md covers the marketer's fake learning file; it is not a drill run.
