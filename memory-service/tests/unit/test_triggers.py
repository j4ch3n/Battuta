import pytest
from battuta_memory.triggers import is_scheduler_trigger


def header(task="battuta-memory-dream", scheduled_for="2026-11-29T03:00:00.000Z", opening="[Scheduled task {task} fired]"):
    return (f"{opening.format(task=task)}\nName: Nightly memory dream\nAction: prompt\nType: cron\n"
            f"Schedule: 0 3 * * *\nScheduled for: {scheduled_for}\n\n")


PROMPT = "Run the memory dream now."


@pytest.mark.parametrize("text", [
    header() + PROMPT,
    header(scheduled_for="unknown") + PROMPT,
    header(task="weekly-review") + PROMPT,
], ids=["dream-trigger", "scheduled-for-unknown", "other-task-id"])
def test_scheduler_header_matches(text):
    assert is_scheduler_trigger(text)


@pytest.mark.parametrize("text", [
    "he said " + header() + PROMPT,
    "Earlier I saw this:\n" + header() + PROMPT,
    header(opening="[Scheduled job {task} fired]") + PROMPT,
    header(opening="[Scheduled task {task} ran]") + PROMPT,
    header(opening="(Scheduled task {task} fired)") + PROMPT,
    header(task="") + PROMPT,
    header().replace("Scheduled for: 2026-11-29T03:00:00.000Z\n", "") + PROMPT,
    PROMPT,
], ids=["quoted-mid-sentence", "leading-text", "job-prefix", "ran-suffix", "parentheses", "empty-id",
        "missing-scheduled-for", "prompt-only"])
def test_look_alikes_do_not_match(text):
    assert not is_scheduler_trigger(text)
