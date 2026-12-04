# Location Client

CoS Pi extension for the owner's Telegram location pins.

- Only the owner's private location pin is read. Edited (live) locations and other chats are ignored.
- Each pin is put in the chat as a note with its coordinates, so the next reply knows where the owner is. No turn starts for the pin itself.
- The latest pin is kept for the `current_location` tool.
- Pins are never saved as home; that is a separate request handled through the memory component.

See [the Telegram extension](https://github.com/llblab/pi-telegram) for the raw-update handler it uses.
