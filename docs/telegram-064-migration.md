# pi-telegram 0.64.0 migration

Operator notes for moving `@llblab/pi-telegram` from 0.60.1 to 0.64.0 for the CoS bot, the `usage-report` companion and the `location-client` companion. Access stays owner-only: group access and Guest access remain off.

## Pin change

| Place                                       | Before   | After    |
| ------------------------------------------- | -------- | -------- |
| `bots/cos-bot/bot.toml` (`packages.pi`)     | `0.60.1` | `0.64.0` |
| `usage-report/package.json` and its lock    | `0.60.1` | `0.64.0` |
| `location-client/package.json` and its lock | `0.60.1` | `0.64.0` |

All three pins must match so the companion command registry and delivery API are the bridge's own.

## Coordinated cutover (IPC v4)

0.64.0 uses local IPC protocol version 4 and rejects version 3 peers before provisioning a Thread. This is not a storage migration, but instances cannot mix.

1. Stop every Pi instance that shares the bot, on every checkout.
2. Upgrade `cos-bot`, `usage-report` and `location-client` together to 0.64.0.
3. Start the instances again.

## Reserved command names

0.64.0 reserves `allow`, `revoke`, `block`, `unblock` and `group`, in addition to the existing built-ins (`stop`, `name`, `new`, `quit`, `abort`, `next`, `continue`, `status`, `queue`, `compact`, `model`, `thinking`, `settings`, `help`, `start`). The only companion command here is `usage` (`usage-report`), which is not reserved, so no rename is needed. `location-client` registers no Telegram commands.

## Access configuration

0.64.0 defaults to owner-only when `profiles.<name>.access` is absent. Setup writes no `access`, `groupReplies`, `groupMessages` or `delivery` key and preserves any the operator added. Our generated `telegram.json` contains no legacy delivery key, so no delivery conversion is needed.

`delivery.chatIds` and `delivery.channels` are only needed to send companion output to extra chats or channels. Delivery to the owner's private chat does not use them.

## Native-lock leftovers

Only if the native-lock preparation from 0.59.3–0.62.x was ever run on a host: stop all Pi processes, then delete `<agent-dir>/telegram-kernel-cutover` and `<agent-dir>/tmp/pi-telegram/runtime/state.json.transaction` before connecting. This is an operator action. Setup and the bots never delete these paths. If that preparation was never run, do nothing.

## Rollback (untested)

Stop all instances first, then revert both pins and the `usage-report` lock together and start again. State written by 0.64.0 has no tested downgrade path. Treat the upgrade as one-way unless you took a backup of the Telegram runtime directory beforehand and restore it with the older version.
