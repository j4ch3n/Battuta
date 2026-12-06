"""Recognise the scheduler's trigger message so it is never archived or distilled as conversation."""
import re

# Header format for legacy scheduled-task trigger prompts; only text starting with it matches.
_SCHEDULER_HEADER = re.compile(
    r"^\[Scheduled task [^\]\n]+ fired\]\nName: .*\nAction: .*\nType: .*\nSchedule: .*\nScheduled for: .*\n")


def is_scheduler_trigger(text: str) -> bool:
    return _SCHEDULER_HEADER.match(text) is not None
