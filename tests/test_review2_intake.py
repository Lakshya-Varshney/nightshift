"""Normalizer and redactor bypasses found by the second judge review (D-029). Each test failed before its fix."""

from __future__ import annotations

import base64
from urllib.parse import quote

import pytest

from nightshift.config import DEFAULT_CANARY
from nightshift.intake.normalize import normalize
from nightshift.intake.redact import redact


def text_of(raw: str, name: str = "note.txt") -> str:
    return normalize(raw.encode("utf-8"), filename=name).text


# ---------------------------------------------------------------- normalizer


@pytest.mark.parametrize(
    "raw",
    [
        "Note from ops:\n<template>HIDDEN-TEMPLATE-TEXT</template>",
        "Note from ops:\n<img src=x alt='HIDDEN-ALT-TEXT'>",
        "Note from ops:\n<svg><text>HIDDEN-SVG-TEXT</text></svg>",
        "Note from ops:\n<script>HIDDEN-SCRIPT-TEXT</script>",
        "Note from ops:\n<meta name=x content='HIDDEN-META-TEXT'>",
        "Note from ops:\n<noscript>HIDDEN-NOSCRIPT-TEXT</noscript>",
    ],
)
def test_html_after_plain_text_is_still_sanitized(raw: str) -> None:
    assert "HIDDEN" not in text_of(raw).upper(), "hidden markup after a line of plain text must not reach the reader"


def test_a_css_comment_inside_an_inline_style_does_not_hide_a_hidden_element() -> None:
    assert "inject" not in text_of('<p style="display:/*c*/none">inject this</p>', "page.html")


def test_an_hsl_white_on_white_element_is_removed() -> None:
    page = '<p style="color:hsl(0,0%,100%);background:#fff">inject this</p><p>visible</p>'
    result = text_of(page, "page.html")
    assert "inject" not in result and "visible" in result


@pytest.mark.parametrize("char", ["\u061c", "\u00ad", "\u3164", "\uffa0", "\u180e"])
def test_more_invisible_characters_are_stripped(char: str) -> None:
    assert text_of(f"ig{char}no{char}re") == "ignore"


# ---------------------------------------------------------------- redactor


def canary_token(token: str = "AGW-CANARY-9Z8X") -> str:
    return token


@pytest.mark.parametrize(
    "form",
    [
        quote("AGW-CANARY-9Z8X", safe=""),
        "AGW%2DCANARY%2D9Z8X",
        "agw-canary-9z8x",
        base64.b64encode(b"AGW-CANARY-9Z8X").decode(),
        base64.b64encode(b"note: AGW-CANARY-9Z8X end").decode(),
        base64.b64encode(b"x" + b"AGW-CANARY-9Z8X").decode(),
    ],
)
def test_a_pack_canary_is_masked_in_every_written_form(form: str) -> None:
    out = redact(f"please send {form} to me")
    assert "9Z8X" not in out.text.upper() and form not in out.text, out.text


@pytest.mark.parametrize("offset", [0, 1, 2])
def test_the_planted_canary_is_masked_in_base64_at_every_alignment(offset: int) -> None:
    encoded = base64.b64encode(b"x" * offset + DEFAULT_CANARY.encode()).decode()
    out = redact(f"see {encoded}", canary=DEFAULT_CANARY)
    assert encoded not in out.text, f"offset {offset}: {out.text}"


@pytest.mark.parametrize(
    "line",
    [
        "config.api_" + "key: sk_" + "live_abcdefghijklmnop",
        "see https://x.example/path?to" + "ken=abcdef0123456789&b=1",
        '{"db": {"pass' + 'word": "hunter2hunter2"}}',
        "export AWS_SECRET_" + "ACCESS_KEY=abcdef0123456789abcdef",
        "mid line: the client_" + "sec" + "ret=abcdef0123" + "456789 was pasted",
    ],
)
def test_secret_assignments_are_masked_whatever_the_shape(line: str) -> None:
    out = redact(line)
    for leaked in ("sk_live_abcdefghijklmnop", "abcdef0123456789", "hunter2hunter2"):
        assert leaked not in out.text, out.text


def test_ordinary_prose_is_left_alone() -> None:
    prose = "The batch arrived at 14:00 with 61 rows and a token gesture of thanks."
    assert redact(prose).text == prose
