"""battuta-marketing call: a tool's JSON result on stdout and exit 0; any failure as a JSON error object on stdout and a
non-zero exit."""

import io
import json
import sys

import pytest
from fakes import campaign_row

from battuta_marketing import cli, tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
# Every tool in the service routes through a Google Ads customer_id, so each one is an account-needing command.
ACCOUNT_TOOLS = [tool["name"] for tool in tools.list_tools()]


def run_call(monkeypatch, capsys, tool: str, stdin: str) -> tuple[int, dict]:
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = cli.main(["call", tool])
    return code, json.loads(capsys.readouterr().out)


def test_a_successful_call_prints_the_tool_result_and_exits_zero(fake_google, monkeypatch, capsys):
    fake_google.rows = [campaign_row(1, "Water purifier - UK", "ENABLED", total_amount_micros=300_000_000)]

    code, output = run_call(monkeypatch, capsys, "ads_campaign_status", json.dumps({"customer_id": ADS_ID}))

    assert code == 0
    assert output["customer_id"] == "1234567890"
    assert output["campaigns"][0]["id"] == 1
    assert output["campaigns"][0]["total_budget"] == 300.0


@pytest.mark.parametrize(
    "tool, stdin, error_type",
    [
        pytest.param("run_gaql", json.dumps({"customer_id": ADS_ID}), "UnknownToolError", id="adloop-tool-name"),
        pytest.param(
            "ads_campaign_status", json.dumps({"customer_id": "12345"}), "ValidationError", id="refused-input"
        ),
        pytest.param("ads_campaign_status", "not json", "JSONDecodeError", id="not-json"),
        pytest.param("ads_campaign_status", "[]", "ValueError", id="not-an-object"),
    ],
)
def test_a_refused_call_prints_a_json_error_and_exits_non_zero(
    fake_google, monkeypatch, capsys, tool, stdin, error_type
):
    code, output = run_call(monkeypatch, capsys, tool, stdin)

    assert code == cli.EXIT_FAILED
    assert set(output) == {"error"}
    assert output["error"]["type"] == error_type
    assert isinstance(output["error"]["message"], str)
    assert fake_google.calls == []


def test_a_google_failure_prints_the_class_and_a_fixed_message_and_exits_non_zero(
    fake_google, monkeypatch, capsys
):
    fake_google.error = RuntimeError("UNAVAILABLE")

    code, output = run_call(monkeypatch, capsys, "ads_campaign_status", json.dumps({"customer_id": ADS_ID}))

    assert code == cli.EXIT_FAILED
    assert output == {"error": {"type": "RuntimeError", "message": cli.FAILED_MESSAGE}}


def test_a_failure_message_with_credential_text_is_not_printed(fake_google, monkeypatch, capsys):
    fake_google.error = RuntimeError("refresh failed for token SECRET-TOKEN-123")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"customer_id": ADS_ID})))

    code = cli.main(["call", "ads_campaign_status"])
    raw = capsys.readouterr().out

    assert code == cli.EXIT_FAILED
    assert "SECRET-TOKEN-123" not in raw
    assert json.loads(raw) == {"error": {"type": "RuntimeError", "message": cli.FAILED_MESSAGE}}


def assert_not_linked(code, raw, tool, fake_google):
    assert code == cli.EXIT_FAILED
    lines = raw.splitlines()
    assert len(lines) == 1
    assert "Traceback" not in raw
    output = json.loads(lines[0])
    assert set(output) == {"error"}
    assert output["error"]["type"] == "NotLinked"
    message = output["error"]["message"]
    assert message.startswith("not linked:")
    assert tool in message
    assert "battuta-project ads link <project> <customer_id>" in message
    assert fake_google.calls == []


@pytest.mark.parametrize("tool", ACCOUNT_TOOLS)
def test_a_call_without_customer_id_prints_one_not_linked_error_object(fake_google, monkeypatch, capsys, tool):
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    code = cli.main(["call", tool])

    assert_not_linked(code, capsys.readouterr().out, tool, fake_google)


@pytest.mark.parametrize("tool", ACCOUNT_TOOLS)
def test_a_call_with_a_blank_customer_id_prints_one_not_linked_error_object(fake_google, monkeypatch, capsys, tool):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"customer_id": "   "})))

    code = cli.main(["call", tool])

    assert_not_linked(code, capsys.readouterr().out, tool, fake_google)


def test_a_not_linked_call_output_parses_as_json_with_type_not_linked(fake_google, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    cli.main(["call", "ads_campaign_status"])

    assert json.loads(capsys.readouterr().out)["error"]["type"] == "NotLinked"
