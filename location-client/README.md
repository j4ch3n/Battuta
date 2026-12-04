# Location Client

CoS Pi extension that keeps the owner's latest Telegram location pin for 30 minutes and exposes it to CoS as the `current_location` tool.

- Only the owner's private location pin is read. Edited (live) locations and other chats pass through untouched.
- The pin is held in memory. It is not logged, not written to disk, and never put in a prompt.
- Pins are never saved as home; that is a separate request handled through the memory component.

See [the Telegram extension](https://github.com/llblab/pi-telegram) for the raw-update handler it uses.
