# Code checks

Run commands from the repository root. Contributor tooling must already be installed with `make setup-checks`: Node.js from `.node-version`, pnpm **10.20.0**, Deno from `.deno-version`, Python **3.12+**, uv, and the Supabase CLI version from `.supabase-version`. Docker must be running for integration checks.

```sh
make check
make check-all
```

- `pnpm format` / `pnpm format:check`: Prettier formatting for repository-owned TypeScript/JavaScript, JSON, YAML, and Markdown, including Edge Functions.
- `pnpm lint`: typed ESLint for Node modules and Deno lint for each function.
- `pnpm typecheck`: TypeScript compiler checks for Node extensions and Deno checks for all function modules and tests.
- `pnpm test:unit`: Vitest Node unit tests and Deno-native function tests.
- `pnpm test:coverage`: Node unit coverage, including untested owned modules; reports are in `agent-mail/coverage/`, `project-spec/coverage/`, `location-client/coverage/`, `usage-report/coverage/`, `assignment-watch/coverage/`, `memory-client/coverage/`, and `assignment-worker/coverage/`. Worker unit tests stub Pi boundaries. Launcher/relocation tests use stub executables; actual Pi startup, assignment handoff, and turn triggering are operator-run acceptance in the worker setup guide, not agent-run probes or SDK-host tests.
- `pnpm --dir agent-mail test:watch`: watch-mode Node unit tests.
- `uv run --project memory-service --locked python -m pytest memory-service/tests -q`: offline Python memory tests. Model provisioning and Pi hardware checks are separate installation run-throughs, not default CI acceptance.
- `pnpm check:support`: shell syntax checks and Python suites under `scripts/bot_setup/tests/`, `scripts/packaging/tests/`, service packages, and `project-context-cli/tests/`, each using its owning locked uv environment.
- Cloudflare Worker packages (`artifact-cf/gdrive-gateway`, `artifact-cf/auth-gateway`, `artifact-cf/auth-callback`): run inside each package with `pnpm install --frozen-lockfile`, `pnpm run cf-typegen`, `pnpm exec vitest run`, `pnpm exec tsc --noEmit`, `pnpm exec tsc -p test --noEmit`, and `pnpm exec wrangler deploy --dry-run -c wrangler.test.jsonc`. The **Deploy Cloudflare Worker** workflow's verify job runs the same steps for the selected option. Deploy-script tests for `scripts/cloudflare/deploy-worker.sh` run under `scripts/packaging/tests/` in `pnpm check:support`. Test workspaces and integration reports live under `/tmp` (canonicalized on macOS), not the checkout. Launcher/setup tests invoke the real Node scheduler helper, so standalone support jobs also need `pnpm install --frozen-lockfile` (already covered by `make setup-checks`).
- Python tests run under pytest. Unit tests live in `tests/unit/test_*.py` and integration tests in `tests/integration/test_*.py` (marked `integration`); shared helpers and fixtures stay at the `tests/` root. `pnpm check:support` runs `python -m pytest <package>/tests -q` once per package in its locked environment. Opt-in integration gates still apply: `BATTUTA_MEMORY_INTEGRATION=1` (memory-service real model) and `BATTUTA_RELEASE_ASSETS`/`BATTUTA_RELEASE_TAG`/`BATTUTA_RELEASE_PLATFORM` (release install, normally via `make check-release`). To run one integration module: `uv run --project <package> --locked python -m pytest <package>/tests/integration/test_<subject>.py`. Project CLI integration covers supported project commands and preservation of opaque metadata and working files.
- `pnpm test:integration`: an isolated local Supabase stack, migration replay, database lint, pgTAP permissions tests, and Vitest integration tests. Uses project `battuta-check`, ports `553xx` and inspector port `8183`; leaves the normal development stack alone. Run only one integration check at a time. The runner prints its retained `/tmp/battuta-check-reports-*` log/JUnit directory.
- `pnpm test:assignments:local`: explicitly uses the already running checkout-local Supabase instance for assignment database/MCP integration. Apply additive migrations and serve the function first. It never resets, starts, migrates, or stops the instance; tests delete only their own records. `supabase test db` runs permissions checks in rolled-back transactions. Never use a production endpoint or display the status JSON containing credentials. The normal isolated integration runner also executes assignment lint/types/database/MCP tests for CI.

The pre-commit hook validates staged skill manifests and catalog entry points, then formats staged files and lints staged code with its runtime-specific configuration. lint-staged preserves partially staged work. `pnpm check:skills` validates all profile selections in the checkout. Run `make check` before pushing; full-project type checks cannot reliably be restricted to staged files.

Use `*.test.ts` for Node unit tests and `*.integration.test.ts` for Node integration tests; new tests are discovered automatically. Co-locate Deno `*.test.ts` files with their function. Every function directory must have `lint`, `check`, and `test` tasks in its `deno.json`; root commands discover directories automatically. Commit updated lockfiles when changing dependencies. CI uses frozen installs/checks.

## CI selection

PRs run checks for affected component directories, including configuration, lockfiles, fixtures, and non-code assets—not only changed file extensions. Selection compares the PR base and head commits, including deletions and both sides of renames.

- Node components run lint, type checks, and unit coverage. Agent Mail changes also check the assignment worker; communication templates, project-management/execute-assignment skill files, and CoS/Manager/Worker skill manifests check Agent Mail and the worker. CoS changes also check the memory client, whose loader test uses its own pinned Pi dependency. Memory unit tests use local mail-contract mocks, not Agent Mail dependencies or fixtures.
- Python service/CLI changes run the affected project's suite; project CLI changes also check the artifact service that depends on it. The artifact setup script and release launcher also select artifact tests that exercise those inputs.
- Edge Function changes check that function. Shared Supabase inputs, including database changes, check all functions.
- Every PR runs formatting, JavaScript lint, shell syntax, and both setup/packaging suites. Those suites cover shared launcher, scheduler, and configuration behavior, including changes to the setup package reused by packaging.
- Workflow/action changes, check-runner changes, root Node tooling, or runtime version changes select all components. Keep the selector's component and dependency mappings current when adding packages or cross-component imports.

Pushes to `main`, merge queues, manual runs, and release validation run the full suite. The stable `Quality gate` requires successful selected checks and permits skipped Node/Deno jobs only when their selection is empty. Local aggregate commands still run everything.

On `main`, Supabase-related changes run a migration dry-run after the Quality gate succeeds, reusing those checks instead of running a second validation suite. To deploy Supabase to production, manually run the **Deploy Supabase** GitHub Actions workflow on `main`. Version tags (`v*`) trigger release validation, candidate verification, and release promotion, but do not deploy Supabase. Database/transport integration checks remain separate from the default CI suite.
