"""The battuta-marketing command: `battuta-marketing call <tool>` reads a JSON argument object on stdin, calls the
tool, and prints its JSON result on stdout.

A failure prints {"error": {"type": ..., "message": ...}} on stdout and exits 1, so a drill reads one stream for both.
"""

import argparse
import json
import sys
from typing import Any

from pydantic import ValidationError

from battuta_marketing import tools
from battuta_marketing.env_file import SettingsFileError

EXIT_FAILED = 1
FAILED_MESSAGE = "tool call failed; see the service log"
NOT_LINKED_MESSAGE = "not linked: tool {tool} has no customer_id; run battuta-project ads link <project> <customer_id>"
# Only these errors' text is shown. Any other exception may carry credential text from Google or AdLoop. A settings file
# error names its path only, never a value.
SHOWN_ERRORS = (ValidationError, tools.UnknownToolError, SettingsFileError)


def _arguments(text: str) -> dict[str, Any]:
    arguments = json.loads(text)
    if not isinstance(arguments, dict):
        raise ValueError("the arguments must be a JSON object")
    return arguments


def _failed(error: Exception, message: str) -> int:
    print(json.dumps({"error": {"type": type(error).__name__, "message": message}}))
    return EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="battuta-marketing", description="Battuta marketing service tools.")
    commands = parser.add_subparsers(dest="command", required=True)
    call = commands.add_parser("call", help="call a tool with the JSON arguments read from stdin")
    call.add_argument("tool", help="the tool's name")
    options = parser.parse_args(argv)
    try:
        arguments = _arguments(sys.stdin.read())
    except Exception as error:  # the input is the caller's own: a ValueError (bad JSON, not an object) shows its text
        return _failed(error, str(error) if isinstance(error, ValueError) else FAILED_MESSAGE)
    if tools.missing_account(options.tool, arguments):
        print(json.dumps({"error": {"type": "NotLinked", "message": NOT_LINKED_MESSAGE.format(tool=options.tool)}}))
        return EXIT_FAILED
    try:
        result = tools.call_tool(options.tool, arguments)
    except Exception as error:  # every failure leaves as the JSON error object, whatever raised it
        return _failed(error, str(error) if isinstance(error, SHOWN_ERRORS) else FAILED_MESSAGE)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
