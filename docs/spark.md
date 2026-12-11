# Spark proactive assistant setup

Spark lets CoS track owner follow-ups and explore durable interests in the background. It applies to the CoS bot on the main machine, in both source and release installs. Influencer installs do not run it.

For the design and runtime contract, see the [Herald service](herald-service.md) reference; this page covers making Spark ready.

## Prerequisites

- The Supabase project has the `curiosity_seeds` migration applied (`supabase/migrations/20261208120000_curiosity_seeds.sql`). Source installs apply it with the normal Supabase workflow; release installs apply it from the release bundle's Supabase files.
- Port `8907` is free on the host. It is the fixed loopback API for CoS's Spark extension; it is not in any bundle's service list.
- Herald and CoS run on the same host, as in every main install.

## Configuration

Add these to the private environment file that both CoS and the Herald service read (`.env` in source installs, the private environment file in release installs):

| Variable                | Required | Value                                                                                                                                                                              |
| ----------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SPARK_LOCAL_TOKEN`     | Yes      | A shared secret, for example `openssl rand -hex 32`. It is passed to every bot and Herald drill process; treat the environment file as private. Do not paste it into chat or logs. |
| `HERALD_OWNER_TIMEZONE` | No       | An IANA timezone for the owner's scheduled check-ins and exploration windows. Unset means `Europe/London`.                                                                         |

CoS does not run without `SPARK_LOCAL_TOKEN`. Source and release configuration, main-bundle service installation and the CoS launchers stop before starting anything, with `Set SPARK_LOCAL_TOKEN in <environment file>`. Upgrading a host whose environment file lacks it requires adding it first. The two Spark Herald drills report a failed run when the token is missing or CoS cannot be reached. If port `8907` is busy, CoS also refuses to start and names the port. Stop the process holding the port, then restart CoS.

## Source and release differences

- **Source install:** run `battuta-bot-setup configure` after editing the environment file. It reconciles the Herald system jobs for Spark in the configured owner timezone.
- **Release install:** the release runbook (RELEASE.md) runs `battuta-herald sync-drill --zip herald-drills.zip --preserve-existing` and `battuta-herald reconcile-system-jobs`. Spark's two drills install as new drills; an existing host copy of either drill is left untouched. To take a newer release's version of them, move the `spark-triage` and `spark-explore` folders out of the Herald drills directory and run the `sync-drill` command again. This discards any local edits to those two drills only.

## Spark-authored drills

Spark can write simple one-off script drills for owner-requested checks. It uses Herald's drill tools through its own tool set: it creates a `spark-<slug>` drill, revises its code, and schedules it once. Spark never schedules recurring work; recurring checks and bigger drills go to Manager.

A triage run creates or changes a follow-up or drill only when the call cites a new owner message; assistant text never counts. The check does not judge whether that message asked for the change.

- Drill code is kept to one short `drill.py`, around 150 lines at most, with no extra modules. This is a prompt rule; the code does not enforce a line limit.
- After two failed prepare or test attempts for one drill in one triage run, Spark stops on that drill and sends CoS an escalation. CoS hands it to Manager, which repairs or removes it.
- Spark has no mailbox and no Telegram access. Its drills, escalations and schedule notes reach the owner only through CoS.

## Owner authorization

Inferred check-ins and researched suggestions are authorized by the owner. Spark does not widen CoS's authority: it never posts, spends, or delegates work, and it sends no direct Telegram messages. A Spark drill runs under Herald like any other drill; it can't reach beyond what its code does. A finding reaches the owner only as a normal CoS reply, and CoS may withhold it.

## Checks

Pre-start (filesystem and environment only):

- `grep -c '^SPARK_LOCAL_TOKEN=.' <private environment file>` prints `1`.
- `lsof -nP -iTCP:8907 -sTCP:LISTEN` prints nothing before CoS starts.

After CoS starts (health, no model or bot calls):

- `curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $SPARK_LOCAL_TOKEN" http://127.0.0.1:8907/state` prints `200`.
- `battuta-herald` system jobs include `battuta-spark-triage` and the two `battuta-spark-explore-*` jobs.

Live product behavior (owner chat, real model replies, Telegram delivery) is checked by the owner.

## Logs and recovery

Spark writes one file per UTC day to `<CoS private .pi>/spark/logs/spark-YYYY-MM-DD.log`, keeping 30 days. Entries name events, job and seed identifiers, and sanitized errors; they never include chat text or secrets. If a run stops early, check the day's file for `trigger_failed` or `request_rejected` events. A busy run is reported as `trigger_busy`, which is normal when triage and exploration overlap.

The two Spark drill jobs record a failed run when `SPARK_LOCAL_TOKEN` is missing, or CoS rejects the request or does not answer. Herald alerts CoS about it, at most once per cooldown (6 hours by default) for each job and error, even if a run succeeds in between. Check that CoS is running and that both services read the same token.

When unprocessed chat is longer than one snapshot, Spark works through it oldest first, one chunk per triage run, with a little earlier conversation repeated for context. Nothing unprocessed is skipped, so a long backlog takes several runs. The one exception is the first run on a chat Spark has not processed before: it reads only the last 24 hours (messages without a timestamp count as recent) and never replays older history.
