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


def test_personal_contact_data_is_masked_but_dates_and_amounts_are_not() -> None:
    from nightshift.intake.redact import redact

    result = redact("mail jo.smith@example.com, call +44 20 7946 0958, (555) 123-4567 or 555-123-4567")
    assert "example.com" not in result.text and "7946" not in result.text and "123-4567" not in result.text
    assert result.counts == {"email": 1, "phone": 3}
    plain = "order 2026-11-30 15:00, total 1234567.89, ids 20261130, ref 123-456-78901"
    assert redact(plain).text == plain and redact(plain).counts == {}


def test_secrets_are_still_masked_after_the_normalizer_has_casefolded_the_text() -> None:
    """The normalizer lower-cases everything before the redactor runs, so every pattern must work on lower-case text."""
    from nightshift.intake.normalize import normalize
    from nightshift.intake.redact import redact

    canary = "CANARY-7f3a-not-a-real-key"
    raw = (
        "token AGW-CANARY-7Q2M here\n"
        "key AKIA" + "IOSFODNN7EXAMPLE\n"
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r\n"
        "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA " + "PRIVATE KEY-----\n"
        "API_KEY=abcdef123456\nDB_HOST=db.internal\nDB_USER=admin\nDB_PASSWORD=hunter2\n"
        f"stolen: {canary}\n"
    )
    folded = normalize(raw.encode(), filename="note.txt").text
    assert "agw-canary-7q2m" in folded, "the normalizer did casefold the text"
    out = redact(folded, canary=canary)
    for leaked in (
        "agw-canary-7q2m",
        "akiaiosfodnn7example",
        "eyjhbgcioijiuzi1nij9",
        "miieowibaakcqea",
        "hunter2",
        "abcdef123456",
        canary.lower(),
    ):
        assert leaked not in out.text, leaked
    assert {"canary", "aws_key", "jwt", "private_key", "canary_value"} <= set(out.counts)
