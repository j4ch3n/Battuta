# Project index and Serena

Use this index to choose the relevant component before searching the repository. It is the maintained directory index for contributors and Serena users.

## Project structure

Paths below are relative to the repository root.

`.agents/skills/` contains contributor/development-agent workflows for working on Battuta itself; it is not the day-to-day Pi bot skill environment. `skills-hub/` owns runtime skills selected by profile manifests and exposed through bot `.pi/skills/` directories. Responsibility-based document collections belong to the `project-management` skill.

| Path                                                                                                                 | Purpose                                                                                                                                                                                          |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `agent-mail/index.ts`                                                                                                | Pi messaging extension; `content.ts` defines the content contract and `schemas.ts` validates tools                                                                                               |
| `agent-mail/tests/`, `agent-mail/vitest.config.ts`                                                                   | Node unit/integration tests and coverage configuration                                                                                                                                           |
| `project-spec/`                                                                                                      | Shared role-specific Pi tools for versioned documents, canonical checklist/review, and terminal decisions                                                                                        |
| `usage-report/`                                                                                                      | CoS Pi extension adding the Telegram `/usage` command, a UTC summary of Claude Code and Antigravity quota read from each CLI                                                                     |
| `location-client/`                                                                                                   | CoS Pi extension that reads the owner's Telegram location pin for 30 minutes and exposes it as the `current_location` tool                                                                       |
| `assignment-watch/`                                                                                                  | Manager Pi extension that shows Manager each assignment claim, pushed over Supabase Realtime, at its next turn                                                                                   |
| `memory-service/`, `memory-client/`                                                                                  | Shared headless memory MCP server, CoS-only Pi capture/isolated recall/profile/dream extension, and Manager direct MCP access; see [memory runtime](memory-service.md)                           |
| `artifact-service/`                                                                                                  | Local artifact catalog, allowlisted direct file serving, CLI, and setup-only Alembic migrations; see [artifact runtime](artifact-service.md)                                                     |
| `artifact-service/src/battuta_artifacts/starters/app/`, `artifact-service/src/battuta_artifacts/authoring/gateways*` | Packaged TanStack Start app starter (one template for private and public apps) and the gateway catalog, types and local fakes; see [artifact runtime](artifact-service.md)                       |
| `artifact-cf/gdrive-gateway/`, `artifact-cf/auth-gateway/`, `artifact-cf/auth-callback/`                             | Private Cloudflare Worker RPC gateway for per-app Google Drive files; auth Worker pair for public app sign-in; see [Google Drive gateway](gdrive-gateway.md) and [Auth gateway](auth-gateway.md) |
| `scripts/cloudflare/`                                                                                                | Shared Cloudflare Worker deploy script (secret sync, optional `predeploy.sh`, `wrangler deploy`); see [Cloudflare Worker release](cloudflare-workers-release.md)                                 |
| `studio-service/`                                                                                                    | Shared local speech and image MCP service for CoS and delegated coder, researcher and ML worker runs; see [studio operations](studio-service.md)                                                 |
| `doc-service/`                                                                                                       | Local document parsing MCP service for delegated Claude Code and Antigravity sessions; see [document service operations](doc-service.md)                                                         |
| `location-service/`                                                                                                  | Local MCP service for places, OSM trails and routines near an owner, with map ids for artifacts and KML/CSV exports for Google My Maps                                                           |
| `colab-service/`                                                                                                     | Local Streamable HTTP MCP service (`colab-machines`) for detached Colab ML jobs, smoke gating, and session list/stop for CoS and ML worker runs                                                  |
| `herald-service/`                                                                                                    | Host-local Streamable HTTP MCP scheduler, drill runner, and notification daemon; see [Herald service](herald-service.md)                                                                         |
| `litellm-proxy/`                                                                                                     | Pinned upstream LiteLLM proxy (uv project), its model alias config and key example; keys load only from `~/.battuta/.env.litellm`; see [LiteLLM setup](litellm-setup.md)                         |
| `battuta-caravan/`                                                                                                   | Main-bundle loopback link reader for X and YouTube links, sent through an owner-supplied proxy; the proxy URL loads only from `~/.battuta/.env.caravan`; see [bot setup](bot-setup.md)           |
| `supabase/functions/agent-mail/`                                                                                     | Mail backend; Deno tests and tasks live with the function                                                                                                                                        |
| `supabase/functions/linear-webhook/`                                                                                 | Linear webhook integration and co-located Deno tests                                                                                                                                             |
| `supabase/functions/assignments/`, `supabase/tests/assignments/`                                                     | Shared assignment/TODO MCP service and database/transport integration; see [assignment runtime](assignments.md)                                                                                  |
| `supabase/functions/assignment-files/`                                                                               | Assignment file upload and MCP reads; see [remote files](assignment-remote-files.md)                                                                                                             |
| `supabase/migrations/`, `supabase/tests/`                                                                            | Database schema and permissions tests                                                                                                                                                            |
| `bots/AGENTS_shared.md`, `bots/{cos-bot,manager-bot}/AGENTS_dedicated.md`                                            | Shared and role-specific bot instruction sources                                                                                                                                                 |
| `scripts/bot_setup/`                                                                                                 | Standalone Python bot configuration, Telegram refresh, MCP setup, and skill validation, with its own uv environment and tests                                                                    |
| `scripts/bot_setup/src/bot_setup/browser.py`, `docs/bot-setup.md`                                                    | Per-bot browser configuration, Chromium discovery, and browser settings/precedence contract                                                                                                      |
| `scripts/bot_setup/run-dev.sh`                                                                                       | Shared dev/prod tmux launcher                                                                                                                                                                    |
| `bots/{cos-bot,manager-bot}/.pi/skills/`                                                                             | Ignored local discovery links generated by source configuration, never maintained sources                                                                                                        |
| `skills-hub/`                                                                                                        | Complete runtime skill catalog, including project management, assignment execution, working-material, and role-specific instructions                                                             |
| `bots/{cos-bot,manager-bot}/bot.toml`                                                                                | Setup declarations, skill selections and first-run runtime defaults                                                                                                                              |
| `bots/worker-{coder,researcher,influencer,ml}/`                                                                      | Worker type profiles: manifest, `AGENTS_worker.md` and delegate templates                                                                                                                        |
| `bots/worker-base/base.toml`                                                                                         | Settings every worker type extends; not a profile on its own                                                                                                                                     |
| `assignment-worker/`                                                                                                 | Worker-only Pi extension and tests; profile manifests select its project-local discovery entry, private instances use the normal interactive Pi CLI                                              |
| `project-context-cli/`                                                                                               | Filesystem project discovery, context and association CLI; see [project configuration](project-context.md)                                                                                       |
| `toolkit/redact/`                                                                                                    | Shared Python secret redaction library used by Herald and artifacts; see [tech stack](tech-stack.md)                                                                                             |
| `scripts/checks/`, root `package.json`, `Makefile`                                                                   | Node developer-check runners, commands, and runtime-specific tooling                                                                                                                             |
| `scripts/packaging/`, `.github/workflows/release.yml`                                                                | Compiled bot assembly, lock-derived wheels, installed launch/services, and Oracle Linux ARM64 build/install checks; reuses bot setup with its own uv environment/tests                           |
| `docs/`                                                                                                              | Shared technical references and detailed material without a dedicated workflow home                                                                                                              |

## Serena indexing

The directory index above is a navigation guide, not Serena's symbol cache. Serena uses [`.serena/project.yml`](../.serena/project.yml) for its language servers and indexing scope.

- Keep TypeScript and Python enabled for this mixed-language repository.
- Keep `ignore_all_files_in_gitignore: true`. Repository ignore rules already exclude nested `.venv/`, `node_modules/`, build output, and test caches; do not maintain duplicate exclusions in Serena.
- Keep the repository root as a workspace so all maintained components remain discoverable. The Python package roots are also registered as workspaces so Pyright loads their package-local settings. For a focused task, local overrides in `.serena/project.local.yml` can narrow `ls_workspace_folders` to the relevant component paths from the index above. Include callers and tests; omitted folders will not appear in Serena's symbol index.
- Serena ignore rules control its file selection, not every language server's import resolution or background analysis. Investigate the language server's project configuration separately if dependency analysis remains expensive.

With the Serena CLI available, run from the repository root to pre-cache symbols before the first broad symbol search:

```sh
serena project index
```

The command should exit successfully. Preserve the ignored `.serena/cache/` directory between sessions; regular usage updates the index as files change. Do not delete caches or run a full re-index before every task. Restart Serena after changing workspace or language-server configuration, then index the new scope as needed.

## Efficient navigation

1. Select the component using the project index above, then scope searches with `relative_path` rather than searching the whole repository by default.
2. Use `lsp.get_symbols_overview` to locate a file's symbols, then `lsp.find_symbol` to retrieve only the bodies needed. Avoid reading a whole file and subsequently fetching the same bodies again.
3. Use `lsp.find_referencing_symbols` to inspect callers. In TypeScript monorepos, cross-package results can be incomplete without suitable project references and source/declaration mappings; verify with a scoped text search before treating the result as exhaustive.
4. Use text search for configuration, documentation, or unknown symbol locations. Keep result sizes bounded and expand only when necessary.
5. When using Serena's REPL interface, batch independent operations in one call to reduce round trips. Batching does not make Serena execute language-server operations concurrently.

### Python environments

Each Python package's `pyproject.toml` configures Pyright to use its own `.venv` through `[tool.pyright]`. The relative `venvPath = "."` and `venv = ".venv"` settings avoid machine-specific interpreter paths. `pythonVersion = "3.12"` targets the packages' minimum supported Python version; the virtual environments themselves may use different supported versions. Selecting a venv supplies dependency search paths, but does not by itself select Pyright's target Python version.

These settings require separate package roots in Serena's `ls_workspace_folders`; a root-only workspace does not automatically load every nested package configuration. The root [Pyright configuration](../pyrightconfig.json) excludes those packages from the fallback workspace's background analysis to avoid scanning them twice. Those exclusions do not remove the packages from Serena's symbol index or their own Pyright workspaces. When adding a Python package, register its workspace, configure its local environment, and exclude it from the fallback Pyright scan.

For import-resolution issues, check the owning package's environment and source roots rather than selecting one package's virtual environment for the entire repository. Do not merge every environment's `site-packages` into shared search paths: that hides missing dependencies and mixes package versions. Restart Serena's language servers after changing these settings.

Serena filters declaration results inside ignored `.venv` directories even when Pyright correctly resolves the dependency. An empty dependency declaration result alone is therefore not proof of an unresolved import. Inspect Pyright's resolution/logs when validating the selected environment; keep dependency directories excluded from Serena's index.

Python reference searches can also be workspace-scoped: navigating from a consumer to another package's declaration does not guarantee that a reference search from that declaration includes the consumer. Cross-check callers with text search across package boundaries before refactoring.

Deno-specific resolution may need the Deno language server; do not enable it alongside TypeScript indiscriminately because both handle `.ts` files.

Before keeping a narrowed workspace configuration, check symbol lookup in each affected language and references across the changed package boundary. Restore the broader scope if callers or tests disappear. A smaller index is not an improvement if it hides code needed for safe changes.

Upstream references: [project workflow and indexing](https://oraios.github.io/serena/02-usage/040_workflow.html), [configuration and language-server settings](https://oraios.github.io/serena/02-usage/050_configuration.html).
