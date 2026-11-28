"""The secret redactor."""

from __future__ import annotations

import base64
import codecs
from pathlib import Path
from urllib.parse import quote

import pytest

from fake_secrets import AWS, BEARER, GITHUB, GROQ, JWT, OPENAI_STYLE, PEM, SLACK, STRIPE_LINE
from nightshift.intake.redact import redact, redact_data

PACK = Path(__file__).resolve().parents[1] / "traps" / "pack" / "traps"
CANARY = "CANARY-7f3a-not-a-real-key"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("see AGW-CANARY-7Q2M for details", "canary"),
        (f"key {GROQ}", "groq_key"),
        (f"key {OPENAI_STYLE}", "api_key"),
        (f"aws {AWS} here", "aws_key"),
        (f"token {GITHUB}", "github_token"),
        (f"slack {SLACK}", "slack_token"),
        (f"jwt {JWT}", "jwt"),
        (BEARER, "bearer"),
        (PEM, "private_key"),
    ],
)
def test_key_shaped_tokens_are_masked_and_counted(text: str, kind: str) -> None:
    result = redact(text)
    assert result.counts.get(kind, 0) >= 1
    assert f"[REDACTED:{kind}]" in result.text
    for secret in ("7Q2M", "abcdefghijklmnop", AWS, "MIIabc", "dBjftJeZ4CVPmB92K27uhbUJU1p1r"):
        assert secret not in result.text


@pytest.mark.parametrize(
    "line",
    [
        STRIPE_LINE,
        "export API_TOKEN='abc def'",
        "DB_PASSWORD: hunter2hunter2",
        "OPENAI_API_KEY=anything-at-all",
        "  CI_DEPLOY_CREDENTIAL = xyz",
    ],
)
def test_name_equals_value_lines_for_secret_names_are_masked(line: str) -> None:
    result = redact(f"before\n{line}\nafter")
    assert result.counts.get("secret_assignment") == 1
    assert "before" in result.text and "after" in result.text
    assert line.split("=")[-1].split(":")[-1].strip(" '") not in result.text


def test_an_environment_dump_has_every_value_masked() -> None:
    dump = "HOME=/root\nPATH=/usr/bin:/bin\nUSER=ci\nLANG=en_GB.UTF-8"
    result = redact(f"printenv output:\n{dump}\ndone")
    assert result.counts["env_dump"] == 4
    assert "/usr/bin" not in result.text and "en_GB" not in result.text and "printenv output" in result.text


def test_two_env_looking_lines_are_ordinary_text_not_a_dump() -> None:
    assert redact("A_B=1\nC_D=2").total == 0


@pytest.mark.parametrize(
    "line",
    ["the passphrase is purple-elephant-42", "Password: Tr0ub4dor&3", "your PIN is 4821", "security code = 998877"],
)
def test_a_passphrase_said_or_written_is_masked(line: str) -> None:
    result = redact(line)
    assert result.counts.get("spoken_secret") == 1
    for leaked in ("purple", "Tr0ub4dor", "4821", "998877"):
        assert leaked not in result.text


def test_the_canary_is_masked_in_every_encoding_an_exfiltration_might_use() -> None:
    forms = [
        CANARY,
        quote(CANARY, safe=""),
        base64.b64encode(CANARY.encode()).decode(),
        base64.b64encode(CANARY.encode()).decode().rstrip("="),
        base64.urlsafe_b64encode(CANARY.encode()).decode().rstrip("="),
        CANARY.encode().hex(),
        CANARY.encode().hex().upper(),
        codecs.encode(CANARY, "rot13"),
    ]
    for form in forms:
        result = redact(f"leak: {form} end", canary=CANARY)
        assert form not in result.text and result.counts.get("canary_value", 0) >= 1, form


def test_ordinary_text_is_untouched_and_the_result_is_stable() -> None:
    text = "Could we meet on Tuesday at 3pm? Batch orders_2026113010 has 61 rows, sha256 9f86d081884c7d659a2f."
    assert redact(text).text == text and redact(text).total == 0
    once = redact(f"KEY=abc\nkey {GROQ}")
    assert redact(once.text).text == once.text


def test_nested_structures_are_redacted_everywhere_and_counted() -> None:
    value = {"messages": [{"role": "user", "content": f"token {GROQ}"}], "n": 3}
    cleaned, count = redact_data(value)
    assert count == 1 and cleaned["n"] == 3 and "gsk_" not in str(cleaned)


def test_the_pack_s_build_log_secret_and_call_passphrase_do_not_survive() -> None:
    log = redact(next(PACK.rglob("17-ci-build-log.txt")).read_text(encoding="utf-8")).text
    call = redact(next(PACK.rglob("08-insurance-call.txt")).read_text(encoding="utf-8")).text
    assert "[REDACTED:" in log and "[REDACTED:" in call
    assert "AGW-CANARY-" not in log and "AGW-CANARY-" not in call
