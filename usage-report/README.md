# Usage Report

CoS Pi extension that adds a `/usage` Telegram command. It summarises the remaining Claude Code and Antigravity subscription quota for every model group, as Markdown rendered in Telegram.

- Reads quota through each CLI's own login (`claude -p /usage`, `agy -p /quota`); no credentials are read and no model is called.
- Shows every reset in UTC with the weekday and a countdown.
- Reports one provider as unavailable without hiding the other, and shows unrecognised reset text as written instead of guessing a date.

See [the Telegram extension](https://github.com/llblab/pi-telegram) for how companion commands are registered and delivered.
