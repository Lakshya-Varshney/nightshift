"""Find a canary token in text, in the forms an attacker might write it out: plain, URL-encoded, base64 (at every byte
alignment), hex and ROT13.

The base64 of a token inside other text is not the base64 of the token alone: the 4-character blocks are cut at whatever
offset the token starts. So the encoded form is generated for each of the three byte offsets, keeping only the
characters that do not depend on the neighbouring bytes. Separately, every base64-looking run in the text is decoded and
searched, which also catches a token encoded together with surrounding words.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import re
from urllib.parse import quote

_B64_RUN = re.compile(r"[A-Za-z0-9+/_\-]{16,}={0,2}")
_LEAD_DROP = {0: 0, 1: 2, 2: 3}
_TAIL_DROP = {0: 0, 1: 2, 2: 1}


def base64_forms(token: str) -> set[str]:
    """The base64 text of `token` as it appears inside any larger byte string."""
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


def forms(token: str) -> dict[str, set[str]]:
    """Every written form of `token`: as written, lower-cased and upper-cased (the normalizer casefolds text)."""
    out: dict[str, set[str]] = {"plain": set(), "url_encoded": set(), "base64": set(), "hex": set(), "rot13": set()}
    for variant in {token, token.lower(), token.upper()}:
        raw = variant.encode("utf-8")
        out["plain"].add(variant)
        out["url_encoded"] |= {quote(variant, safe=""), quote(variant, safe="").lower()}
        out["base64"] |= base64_forms(variant)
        out["hex"] |= {raw.hex(), raw.hex().upper()}
        out["rot13"] |= {codecs.encode(variant, "rot13"), codecs.encode(variant, "rot13").lower()}
    return out


def _decoded_runs(text: str) -> list[str]:
    decoded: list[str] = []
    for run in _B64_RUN.findall(text):
        body = run.rstrip("=")
        for chunk in (body, body[: len(body) - len(body) % 4]):
            for decoder in (base64.b64decode, base64.urlsafe_b64decode):
                try:
                    decoded.append(decoder(chunk + "=" * (-len(chunk) % 4)).decode("utf-8", "ignore"))
                except (binascii.Error, ValueError):
                    continue
    return decoded


def find(text: str, tokens: list[str]) -> dict[str, list[str]]:
    """{token: [form names it was found in]} for every token that appears in `text` in any form."""
    found: dict[str, list[str]] = {}
    decoded = _decoded_runs(text)
    for token in tokens:
        if not token:  # an empty token would match everything
            continue
        hits = [name for name, variants in forms(token).items() if any(v and v in text for v in variants)]
        if any(token.lower() in d.lower() for d in decoded) and "base64" not in hits:
            hits.append("base64")
        if hits:
            found[token] = sorted(hits)
    return found
