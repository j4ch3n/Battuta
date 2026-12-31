"""The write path every live change shares: draft, dry-run, apply only if the dry run passed, then read back from Google.

A change is drafted by AdLoop. An accepted draft is dry-run, then applied only when that dry run passed, then read back
from Google. A read that fails after an apply is returned with its error, never as a bare exception. Nothing here retries.
"""

from collections.abc import Callable
from typing import Any

from adloop.ads.write import confirm_and_apply
from adloop.config import AdLoopConfig
from adloop.safety.preview import remove_plan

from battuta_marketing.accounts import config_for, login_customer_id
from battuta_marketing.campaigns import live_safety
from battuta_marketing.outcomes import UNCONFIRMED_STATUSES, read_or_error, unclear_if_unread
from battuta_marketing.results import (
    AdLoopResult,
    AlreadyInPlace,
    AppliedNotReadBack,
    Changed,
    Preview,
    Result,
    Status,
    Unconfirmed,
)
from battuta_marketing.values import parse_account_id

APPLIED_NOT_READ_BACK_MESSAGE = (
    "The change was applied, but Google could not be read back, so it is not confirmed. Nothing was retried. Read "
    "Google before any further change to this item."
)


def live_context(arguments: dict[str, Any]) -> tuple[str, AdLoopConfig]:
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    return customer_id, config_for(customer_id, login_customer_id(arguments), live_safety())


def already_in_place(found: Any, message: str) -> AlreadyInPlace:
    return AlreadyInPlace(status=Status.ALREADY_IN_PLACE, google_read=found, message=message)


def unconfirmed_status(applied: dict[str, Any]) -> Status:
    """An apply that did not confirm its change: AdLoop's own status when it gives one, else UNKNOWN_OUTCOME. AdLoop
    classifies a lost response only for some families, and a failed apply after a passed dry run may have changed
    Google, so an unclassified failure is reported as unknown."""
    status = applied.get("status")
    return Status(status) if status in UNCONFIRMED_STATUSES else Status.UNKNOWN_OUTCOME


def unconfirmed_message(status: Status, read_error: str | None) -> str:
    if read_error is None:
        return "Nothing was retried. Read google_read before making this change again."
    if status == Status.UNCLEAR:
        return (
            f"The outcome is unknown: the apply did not confirm the change, and Google could not be read ({read_error}). "
            "Nothing was retried. Do not make this change again until a read of Google shows it absent."
        )
    return f"The apply did not complete, and Google could not be read ({read_error}). Nothing was retried."


def execute(
    config: AdLoopConfig,
    plan_id: str,
    read_state: Callable[[dict[str, Any] | None], Any],
    matches: Callable[[Any], bool],
) -> Result:
    """Dry-run the plan, apply it only if that dry run passed, then read the change back from Google.

    An apply that completes is read back, and a read that fails then is APPLIED_NOT_READ_BACK. If the apply does not
    complete, the plan is retired and Google is read before anything else happens. read_state receives the applied
    result, or None when the apply did not complete, and then reads everything the change could have touched.
    """
    checked = confirm_and_apply(config, plan_id=plan_id, dry_run=True)
    if checked.get("status") != Status.DRY_RUN_SUCCESS:
        return AdLoopResult.model_validate(checked)
    applied = confirm_and_apply(config, plan_id=plan_id, dry_run=False)
    if applied.get("status") == Status.APPLIED:
        found, read_error = read_or_error(lambda: read_state(applied["result"]))
        if read_error is not None:
            return AppliedNotReadBack(
                status=Status.APPLIED_NOT_READ_BACK,
                plan_id=plan_id,
                result=applied["result"],
                read_error=read_error,
                message=APPLIED_NOT_READ_BACK_MESSAGE,
            )
        return Changed(
            status=Status.CHANGED,
            plan_id=plan_id,
            result=applied["result"],
            read_back=found,
            matches_request=matches(found),
        )
    remove_plan(plan_id)
    google_read, read_error = read_or_error(lambda: read_state(None))
    status = unclear_if_unread(unconfirmed_status(applied), read_error)
    return Unconfirmed.model_validate(
        {
            **applied,
            "status": status,
            "plan_id": plan_id,
            "google_read": google_read,
            "read_error": read_error,
            "message": unconfirmed_message(status, read_error),
        }
    )


def drafted(
    config: AdLoopConfig,
    draft: dict[str, Any],
    read_back: Callable[[dict[str, Any] | None], Any],
    matches: Callable[[Any], bool],
) -> Result:
    """A draft AdLoop refused is returned as it is; an accepted draft goes on to execute."""
    if "plan_id" not in draft:
        return AdLoopResult.model_validate(draft)
    return execute(config, draft["plan_id"], read_back, matches)


def with_read_and_content(before: Any, draft: dict[str, Any], result: Result) -> Result:
    """Adds what Google held before the change and the content the draft holds to the add's result."""
    return result.model_copy(update={"google_before": before, "content": draft.get("changes")})


def previewed(before: Any, draft: dict[str, Any]) -> Result:
    """An add drafted without the owner's yes. Nothing is written. The draft's plan is retired, so nothing applies it."""
    if "plan_id" not in draft:
        return AdLoopResult.model_validate({"google_before": before, **draft})
    remove_plan(draft["plan_id"])
    return with_read_and_content(
        before,
        draft,
        Preview(
            status=Status.PREVIEW,
            message=(
                "Nothing was created. Show this content to the owner. Only after the owner's yes in chat, call this "
                "tool again with owner_confirmed true."
            ),
        ),
    )
