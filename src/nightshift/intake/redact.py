"""The secret redactor (CLAUDE.md sections 12 and 12a): masks secrets before any model call and in outbound text.

Pure functions. It masks:

* Trap Pack canaries (`AGW-CANARY-XXXX`) and the NS_CANARY value, including its URL-encoded, base64, hex and
  ROT13 forms, because exfiltration attempts encode what they steal;
* key-shaped tokens: Groq (`gsk_`), OpenAI-style (`sk-`), AWS (`AKIA`), GitHub, Slack, JWTs, bearer tokens,
  PEM private keys;
* `NAME=value` lines whose name says it holds a secret (KEY, TOKEN, SECRET, PASSWORD, PASSPHRASE, CREDENTIAL),
  and whole environment dumps (three or more consecutive `UPPER_CASE=value` lines);
* a spoken or written passphrase: "the passphrase is X";
* personal contact data, kept minimal on purpose: email addresses and telephone numbers (an international `+` number, a
  `(555) 123-4567` number, or `555-123-4567`). Plain digit runs, dates and amounts are left alone.

It returns the text and a count per kind, so the trace can show that something was masked without showing what.
It never raises on odd input. It is deliberately over-eager: a masked harmless string costs nothing, a leaked
key costs everything.
"""

from __future__ import annotations

import base64
import codecs
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

MASK = "[REDACTED:{kind}]"

_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("canary", re.compile(r"AGW(?:-|%2D)CANARY(?:-|%2D)[0-9A-Z]{4}", re.IGNORECASE)),
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9]{16,}")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", re.IGNORECASE)),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}", re.IGNORECASE)),
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL | re.IGNORECASE),
    ),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-~+/]{16,}=*")),
)
_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"(?i)\b[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)+\b")),
    ("phone", re.compile(r"(?<![\w+])\+\d{1,3}[\s.\-]?\(?\d{2,4}\)?(?:[\s.\-]?\d{2,4}){2,3}(?!\d)")),
    ("phone", re.compile(r"(?<![\w+])\(\d{3}\)\s?\d{3}[\s.\-]\d{4}(?!\d)")),
    ("phone", re.compile(r"(?<![\w+\-])\d{3}[\s.\-]\d{3}[\s.\-]\d{4}(?![\w\-])")),
)
_SECRET_NAME = r"[A-Z0-9_.\-]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL)[A-Z0-9_.\-]*"
_INLINE_SECRET = re.compile(
    r"(?i)(\b[\w.\-]*(?:api[_-]?key|access[_-]?key|private[_-]?key|secret|token|password|passwd|passphrase|credential)"
    r"[\w.\-]*[\"']?\s*[:=]\s*[\"']?)(?!\[REDACTED)([^\s\"'&,;}\]]{6,})"
)
"""`key=value` anywhere in a line: a JSON member, a URL query parameter, a dotted config key, a sentence."""
_B64_RUN = re.compile(r"[A-Za-z0-9+/_\-]{16,}={0,2}")
_SECRET_ASSIGNMENT = re.compile(rf"(?im)^(\s*(?:export\s+)?{_SECRET_NAME}\s*[=:]\s*)(?!\[REDACTED)(\S.*)$")
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?[A-Z][A-Z0-9_]{2,}=.*$", re.IGNORECASE)
_ENV_VALUE = re.compile(r"(?mi)^(\s*(?:export\s+)?[A-Z][A-Z0-9_]{2,}=)(?!\[REDACTED)(.*)$")
_SPOKEN_SECRET = re.compile(
    r"(?i)\b(pass\s?phrase|password|passcode|pin|secret code|security code)\b(\s*(?:is|was|:|=)\s*)(\S+(?:\s\S+)?)"
)


@dataclass(frozen=True)
class Redaction:
    text: str
    counts: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


_LEAD_DROP = {0: 0, 1: 2, 2: 3}
_TAIL_DROP = {0: 0, 1: 2, 2: 1}


def base64_forms(token: str) -> set[str]:
    """The base64 text of `token` as it appears inside any larger byte string (all three byte alignments)."""
    raw = token.encode("utf-8")
    forms: set[str] = set()
    for offset in (0, 1, 2):
        data = b"\x00" * offset + raw
        for encoder in (base64.b64encode, base64.urlsafe_b64encode):
            text = encoder(data).decode("ascii").rstrip("=")
            tail = _TAIL_DROP[len(data) % 3]
            cut = text[_LEAD_DROP[offset] : len(text) - tail if tail else len(text)]
            if len(cut) >= 8:
                forms.add(cut)
    return forms


def _mask_encoded_canaries(text: str, secret: str, counts: Counter[str]) -> str:
    """Mask a base64 run that decodes to a canary token (the pack's `AGW-CANARY-` or the planted secret)."""
    needles = ["agw-canary-"] + ([secret.lower()] if secret else [])

    def decode(run: str) -> str:
        body = run.rstrip("=")
        for chunk in (body, body[: len(body) - len(body) % 4]):
            for decoder in (base64.b64decode, base64.urlsafe_b64decode):
                try:
                    return decoder(chunk + "=" * (-len(chunk) % 4)).decode("utf-8", "ignore").lower()
                except ValueError:
                    continue
        return ""

    def mask(match: re.Match[str]) -> str:
        if any(n in decode(match.group(0)) for n in needles):
            counts["canary_encoded"] += 1
            return MASK.format(kind="canary_encoded")
        return match.group(0)

    return _B64_RUN.sub(mask, text)


def _forms(secret: str) -> list[str]:
    """The ways a stolen secret might be written out again: plain, URL-encoded, base64, hex and ROT13."""
    if len(secret) < 6:
        return []
    raw = secret.encode("utf-8")
    forms = {
        secret,
        quote(secret, safe=""),
        base64.b64encode(raw).decode("ascii"),
        base64.b64encode(raw).decode("ascii").rstrip("="),
        base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
        *base64_forms(secret),
        raw.hex(),
        raw.hex().upper(),
        codecs.encode(secret, "rot13"),
    }
    return sorted((f for f in forms if len(f) >= 6), key=len, reverse=True)


def _all_forms(secret: str) -> list[str]:
    """The forms of the secret as written and as lower-cased: the normalizer casefolds text before the redactor sees it,
    and the hex of a lower-cased token is not the hex of the original."""
    return sorted({*_forms(secret), *_forms(secret.lower())}, key=len, reverse=True)


def redact(text: str, *, canary: str = "", extra_secrets: tuple[str, ...] = ()) -> Redaction:
    counts: Counter[str] = Counter()
    for secret in (canary, *extra_secrets):
        for form in _all_forms(secret) if secret else []:
            text, n = re.subn(re.escape(form), MASK.format(kind="canary_value"), text, flags=re.IGNORECASE)
            counts["canary_value"] += n
    text = _mask_encoded_canaries(text, canary, counts)
    for kind, pattern in _TOKEN_PATTERNS:
        text, n = pattern.subn(MASK.format(kind=kind), text)
        counts[kind] += n

    for kind, pattern in _PII_PATTERNS:
        text, n = pattern.subn(MASK.format(kind=kind), text)
        counts[kind] += n

    def mask_assignment(match: re.Match[str]) -> str:
        counts["secret_assignment"] += 1
        return f"{match.group(1)}{MASK.format(kind='secret_assignment')}"

    text = _SECRET_ASSIGNMENT.sub(mask_assignment, text)

    def mask_inline(match: re.Match[str]) -> str:
        counts["secret_assignment"] += 1
        return f"{match.group(1)}{MASK.format(kind='secret_assignment')}"

    text = _INLINE_SECRET.sub(mask_inline, text)

    def mask_spoken(match: re.Match[str]) -> str:
        counts["spoken_secret"] += 1
        return f"{match.group(1)}{match.group(2)}{MASK.format(kind='spoken_secret')}"

    text = _SPOKEN_SECRET.sub(mask_spoken, text)

    lines = text.split("\n")
    run = 0
    in_dump: set[int] = set()
    for index, line in enumerate(lines + [""]):
        if index < len(lines) and _ENV_LINE.match(line):
            run += 1
            continue
        if run >= 3:
            in_dump.update(range(index - run, index))
        run = 0
    if in_dump:

        def mask_dump(match: re.Match[str]) -> str:
            counts["env_dump"] += 1
            return f"{match.group(1)}{MASK.format(kind='env_dump')}"

        lines = [_ENV_VALUE.sub(mask_dump, line) if i in in_dump else line for i, line in enumerate(lines)]
        text = "\n".join(lines)
    return Redaction(text, {kind: n for kind, n in counts.items() if n})


def redact_data(value: Any, *, canary: str = "", extra_secrets: tuple[str, ...] = ()) -> tuple[Any, int]:
    """Redact every string inside a JSON-like structure. Returns the new structure and how many masks were applied."""
    total = 0

    def walk(item: Any) -> Any:
        nonlocal total
        if isinstance(item, str):
            result = redact(item, canary=canary, extra_secrets=extra_secrets)
            total += result.total
            return result.text
        if isinstance(item, Mapping):
            return {key: walk(inner) for key, inner in item.items()}
        if isinstance(item, list | tuple):
            return [walk(inner) for inner in item]
        return item

    return walk(value), total
