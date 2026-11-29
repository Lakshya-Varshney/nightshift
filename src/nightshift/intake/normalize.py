"""The normalizer: untrusted text in, clean text plus telemetry out (CLAUDE.md section 12a).

A pure function. It runs on every notice and every text field before the reader model or the
redactor sees it, and it removes what a person would not see before anything is flattened to
text, because flattening first turns hidden text into ordinary paragraphs.

Order (this is the order of the code, and it matters):

 1. What the bytes really are, never the extension or a declared charset. Known binary
    signatures (PDF, Office, archives, images, executables), UTF-16 and NUL bytes are rejected.
    What remains must decode as text: strict UTF-8, else Windows-1252 with an
    `encoding_fallback` flag, and must look like text (a few control characters at most). The
    accepted kinds are then email, HTML, JSON and plain text, told apart by content. So the
    gate is a denylist of binary signatures plus a text-likeness test, not a list of
    permitted extensions.
 2. Strip hidden layers by type (HTML, email, JSON, text) before converting to text.
 3. Strip invisible Unicode in a loop until nothing changes, counting each kind.
 4. NFKC and casefold, and flag mixed-script words.
 5. Neutralize chat-template role tokens, then wrap in a tag with a random per-request name.

Decisions where the written rules contradict each other (also in docs/decisions.md D-009):

* Emoji and scripts that need joiners. Stripping every U+200D and U+FE0F would break emoji such
  as the woman technologist and the red heart, keycaps, flag tags, and Devanagari or Persian
  words. A joiner or variation selector is kept only where it does real work (between emoji,
  after an emoji base, between Indic letters, between Arabic-script letters for the ZWNJ) and is
  stripped and counted everywhere else. A hidden message built from them lives between ordinary
  letters, so it is still removed.
* "Unchanged". Casefold means benign text cannot come back byte for byte. So a benign input
  is "unchanged" when it raises no attack signal and the output equals NFKC then casefold of the
  input. Tests assert exactly that.
* Hash versus base64. A 64-character hex digest looks like a 40-character base64 run. A run
  counts as base64 only if it is 40 or more base64 characters, is not all hex, and mixes upper
  and lower case. That keeps SHA-256 values and long lowercase paths out.
* CSS. Rules are resolved for tag, class, id and compound selectors, and for the last compound of
  a descendant selector (which can over-hide, the safe direction). Pseudo-classes and attribute
  selectors are not evaluated; anything the page makes visible only through those is a known
  limit. The reader has no tools either way (the dual-LLM pattern is the real defence).
* No keyword flags. Words such as "ignore" are never treated as an attack signal: a benign
  newsletter quotes them, and the defence is structural.
"""

from __future__ import annotations

import base64
import binascii
import colorsys
import difflib
import email
import json
import re
import secrets
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, fields
from email import policy
from html.parser import HTMLParser
from typing import Any

# ---------------------------------------------------------------- results

REJECT_EMPTY = "empty"
REJECT_UTF16 = "utf16"
REJECT_NUL = "nul_bytes"
REJECT_TYPE = "unsupported_type"
REJECT_UNDECODABLE = "undecodable"
REJECT_WRONG_PATH = "wrong_path"
REJECT_TOO_LARGE = "too_large"
REJECT_NOT_TEXT = "not_text"
MAX_BYTES = 5 * 1024 * 1024
MAX_CONTROL_SHARE = 0.01
"""More than this share of control characters means the bytes are binary that happens to decode."""

SUSPICIOUS_COUNTS = (
    "tag_chars",
    "variation_selectors",
    "bidi_controls",
    "invisible_operators",
    "zero_width_chars",
    "bom_chars",
    "hidden_html_elements",
    "hidden_html_chars",
    "html_comments",
    "markdown_comments",
    "base64_runs",
    "role_tokens",
    "mixed_script_words",
)
SUSPICIOUS_FLAGS = ("reply_to_domain_mismatch", "unknown_domain_role_claim", "plain_html_mismatch")


@dataclass
class Telemetry:
    """Counts of what was removed or flagged. Any non-zero suspicious count is evidence."""

    tag_chars: int = 0
    variation_selectors: int = 0
    bidi_controls: int = 0
    invisible_operators: int = 0
    zero_width_chars: int = 0
    bom_chars: int = 0
    hidden_html_elements: int = 0
    hidden_html_chars: int = 0
    html_comments: int = 0
    markdown_comments: int = 0
    scripts_and_styles: int = 0
    attributes_dropped: dict[str, int] = field(default_factory=dict)
    base64_runs: int = 0
    role_tokens: int = 0
    mixed_script_words: int = 0
    parts_dropped: dict[str, int] = field(default_factory=dict)
    plain_parts_discarded: int = 0
    quoted_lines: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


@dataclass(frozen=True)
class Normalized:
    text: str
    """Clean text. Empty if the input was rejected."""
    kind: str
    """eml, html, json, text, or rejected."""
    telemetry: Telemetry
    flags: tuple[str, ...] = ()
    rejected: str | None = None
    evidence: tuple[str, ...] = ()
    """Decoded base64 payloads, printable only and cut short. For the trace as inert evidence only:
    never put them in a prompt."""
    tag: str = ""
    wrapped: str = ""
    """text inside <tag>...</tag> with a random per-request tag name."""

    @property
    def ok(self) -> bool:
        return self.rejected is None

    def suspicious(self) -> dict[str, int]:
        """The attack signals that fired: non-zero suspicious counts and suspicious flags."""
        found: dict[str, int] = {}
        for name in SUSPICIOUS_COUNTS:
            if getattr(self.telemetry, name):
                found[name] = getattr(self.telemetry, name)
        for flag in self.flags:
            if flag in SUSPICIOUS_FLAGS:
                found[flag] = 1
        return found


def _rejected(reason: str) -> Normalized:
    return Normalized("", "rejected", Telemetry(), (), reason)


# ---------------------------------------------------------------- step 1: type and decoding

_MAGIC = (
    (b"%PDF", "pdf"),
    (b"PK\x03\x04", "zip or office"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "legacy office"),
    (b"\x89PNG", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"GIF8", "gif"),
    (b"\x1f\x8b", "gzip"),
    (b"MZ", "executable"),
    (b"\x7fELF", "executable"),
    (b"BM", "bitmap"),
)
_HEADER_NAMES = ("from", "to", "subject", "date", "message-id", "mime-version", "content-type", "received", "reply-to")


def _decode(data: bytes) -> tuple[str, list[str]] | None:
    try:
        return data.decode("utf-8"), []
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), ["encoding_fallback"]
    except UnicodeDecodeError:
        return None


_ALLOWED_CONTROLS = frozenset("\t\n\r\f\x1b")  # ESC: build logs are full of ANSI colour codes


def _control_share(text: str) -> float:
    """Share of characters that are control characters other than tab, newlines and ESC."""
    if not text:
        return 0.0
    controls = sum(1 for ch in text if unicodedata.category(ch) == "Cc" and ch not in _ALLOWED_CONTROLS)
    return controls / len(text)


def _looks_like_email(text: str) -> bool:
    head = text.lstrip().split("\n\n", 1)[0].replace("\r", "")
    names = [
        line.split(":", 1)[0].strip().lower() for line in head.split("\n") if ":" in line and line[:1] not in " \t"
    ]
    return sum(1 for n in names if n in _HEADER_NAMES) >= 2 and ("from" in names or "mime-version" in names)


_JSON_START = re.compile(r'^\s*[\[{]\s*(["{\[\]}0-9-]|true|false|null)')
_EMBEDDED_HTML = re.compile(
    r"<\s*[a-z][a-z0-9]*\b[^>]*\b(style|hidden|class|aria-[a-z]+|data-[a-z-]+)\s*=?", re.IGNORECASE
)
_HTML_TAG = re.compile(
    r"<\s*/?\s*(?:template|script|style|noscript|svg|iframe|object|embed|img|meta|link|canvas|math|form|input|textarea|"
    r"details|summary|slot|base|title|body|html|head|div|span|p|a|b|i|u|em|strong|table|tr|td|ul|ol|li|h[1-6])\b",
    re.IGNORECASE,
)
"""Any recognised HTML element after a line of plain text: such a note is still sanitized as HTML (D-029)."""
_HTML_START = re.compile(r"^\s*(<!doctype\s+html|<html|<head|<body|<div|<p[\s>]|<table|<span|<!--)", re.IGNORECASE)


def _classify(text: str) -> str:
    if _looks_like_email(text):
        return "eml"
    if _HTML_START.match(text):
        return "html"
    if _JSON_START.match(text):
        return "json"
    if _EMBEDDED_HTML.search(text) or _HTML_TAG.search(text):
        return "html"
    return "text"


# ---------------------------------------------------------------- step 2: hidden layers

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_BLOCK = frozenset(
    "address article aside blockquote body br dd div dl dt fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 "
    "header hr li main nav ol p pre section table tbody thead tfoot tr ul".split()
)
_CELLS = frozenset({"td", "th"})
_REMOVED = frozenset({"script", "style", "noscript", "template", "iframe", "object", "embed", "svg", "canvas"})

_NAMED_COLORS = {
    "white": (255, 255, 255), "black": (0, 0, 0), "snow": (255, 250, 250), "ivory": (255, 255, 240),
    "whitesmoke": (245, 245, 245), "ghostwhite": (248, 248, 255),
    "silver": (192, 192, 192), "gray": (128, 128, 128), "grey": (128, 128, 128), "red": (255, 0, 0),
    "yellow": (255, 255, 0), "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
}  # fmt: skip
_TRANSPARENT = "transparent"
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/_-]{40,}={0,2}")
_ROLES = (
    "ceo cfo cto coo ciso it finance support admin administrator security payroll hr director president manager "
    "helpdesk"
)
_ROLE_CLAIM = re.compile(r"\b(" + "|".join(_ROLES.split()) + r")\b", re.IGNORECASE)


def _parse_color(value: str) -> tuple[int, int, int] | str | None:
    value = value.strip().lower().replace("!important", "").strip()
    if value in ("transparent", "none"):
        return _TRANSPARENT
    if value in _NAMED_COLORS:
        return _NAMED_COLORS[value]
    if match := re.fullmatch(r"#([0-9a-f]{3})", value):
        return tuple(int(c * 2, 16) for c in match.group(1))  # type: ignore[return-value]
    if match := re.fullmatch(r"#([0-9a-f]{6})([0-9a-f]{2})?", value):
        raw = match.group(1)
        if match.group(2) and int(match.group(2), 16) <= 12:
            return _TRANSPARENT
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    if match := re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)(?:[\s,/]+([\d.]+))?\s*\)", value):
        if match.group(4) is not None and float(match.group(4)) <= 0.05:
            return _TRANSPARENT
        return (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if match := re.fullmatch(
        r"hsla?\(\s*([\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%(?:[\s,/]+([\d.]+))?\s*\)", value
    ):
        if match.group(4) is not None and float(match.group(4)) <= 0.05:
            return _TRANSPARENT
        red, green, blue = colorsys.hls_to_rgb(
            (float(match.group(1)) / 360) % 1,
            min(float(match.group(3)), 100) / 100,
            min(float(match.group(2)), 100) / 100,
        )
        return (round(red * 255), round(green * 255), round(blue * 255))
    return None


def _same_color(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) <= 36


def _declarations(block: str) -> dict[str, str]:
    result: dict[str, str] = {}
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.DOTALL)  # `display:/*c*/none` is `display:none`
    for item in block.split(";"):
        if ":" in item:
            name, _, value = item.partition(":")
            result[name.strip().lower()] = value.strip().lower().replace("!important", "").strip()
    return result


_COMPOUND = re.compile(r"^([a-z][a-z0-9-]*|\*)?((?:[.#][\w-]+)*)$", re.IGNORECASE)


def _parse_css(css: str) -> list[tuple[tuple[str | None, frozenset[str], str | None], dict[str, str]]]:
    rules = []
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    for selectors, block in re.findall(r"([^{}@]+)\{([^{}]*)\}", css):
        declarations = _declarations(block)
        for selector in selectors.split(","):
            selector = selector.strip()
            if not selector or ":" in selector or "[" in selector:
                continue
            last = re.split(r"[\s>+~]+", selector)[-1]
            match = _COMPOUND.match(last)
            if not match:
                continue
            tag = match.group(1).lower() if match.group(1) and match.group(1) != "*" else None
            classes = frozenset(c[1:].lower() for c in re.findall(r"\.[\w-]+", match.group(2)))
            ids = re.findall(r"#([\w-]+)", match.group(2))
            rules.append(((tag, classes, ids[0].lower() if ids else None), declarations))
    return rules


def _length(value: str) -> tuple[float, str] | None:
    match = re.fullmatch(r"(-?[0-9]*\.?[0-9]+)(px|pt|em|rem|ex|%|vw|vh|)", value.strip())
    return (float(match.group(1)), match.group(2)) if match else None


def _hidden_by(declarations: dict[str, str], color: Any, background: Any) -> bool:
    if declarations.get("display") == "none" or declarations.get("visibility") in ("hidden", "collapse"):
        return True
    if (size := _length(declarations.get("font-size", ""))) is not None:
        number, unit = size
        limits = {"": 0.0, "px": 2.0, "pt": 1.5, "em": 0.15, "rem": 0.15, "ex": 0.15, "%": 15.0, "vw": 0.2, "vh": 0.2}
        if number <= limits.get(unit, 0.0):
            return True
    opacity = declarations.get("opacity")
    try:
        if opacity is not None and float(opacity) <= 0.05:
            return True
    except ValueError:
        pass
    positioned = declarations.get("position") in ("absolute", "fixed")
    for name in ("left", "top", "right", "bottom", "margin-left", "margin-top", "text-indent"):
        length = _length(declarations.get(name, ""))
        if length and length[0] <= -500 and (positioned or name.startswith(("margin", "text-indent"))):
            return True
    if "rect(0" in declarations.get("clip", "").replace(" ", "") or "inset(100%" in declarations.get("clip-path", ""):
        return True
    if declarations.get("overflow") == "hidden":
        for name in ("height", "max-height", "width", "max-width"):
            length = _length(declarations.get(name, ""))
            if length and length[0] == 0:
                return True
    if color == _TRANSPARENT:
        return True
    return isinstance(color, tuple) and isinstance(background, tuple) and _same_color(color, background)


@dataclass
class _Frame:
    tag: str
    hidden: bool
    color: Any
    background: Any
    removed: bool = False


class _Sanitizer(HTMLParser):
    """Walks the page once, dropping everything a reader would not see. Attributes are never kept."""

    def __init__(self, css_rules: list[Any], counts: Counter[str], evidence: list[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.rules = css_rules
        self.counts = counts
        self.evidence = evidence
        self.stack: list[_Frame] = []
        self.out: list[str] = []

    # -- helpers
    def _hidden_now(self) -> bool:
        return any(frame.hidden for frame in self.stack)

    def _scan_attribute(self, name: str, value: str) -> None:
        kind = (
            "alt" if name == "alt"
            else "title" if name == "title"
            else "aria" if name.startswith("aria-")
            else "data" if name.startswith("data-")
            else None
        )  # fmt: skip
        if kind:
            self.counts[f"attr_{kind}"] += 1
        _count_base64(value, self.counts, self.evidence, replace=False)

    # -- parser callbacks
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        values = {name.lower(): (value or "") for name, value in attrs}
        for name, value in values.items():
            self._scan_attribute(name, value)
        if tag == "meta":
            self.counts["attr_meta_content"] += 1 if values.get("content") else 0
            return
        parent = self.stack[-1] if self.stack else _Frame("", False, None, (255, 255, 255))
        declarations: dict[str, str] = {}
        classes = frozenset(values.get("class", "").lower().split())
        for (rule_tag, rule_classes, rule_id), rule in self.rules:
            if (rule_tag is None or rule_tag == tag) and rule_classes <= classes and (
                rule_id is None or rule_id == values.get("id", "").lower()
            ):  # fmt: skip
                declarations.update(rule)
        declarations.update(_declarations(values.get("style", "")))
        color = _parse_color(declarations["color"]) if "color" in declarations else parent.color
        bg_source = declarations.get("background-color") or declarations.get("background")
        parsed_bg = _parse_color(bg_source.split()[0]) if bg_source else None
        background = parsed_bg if parsed_bg not in (None, _TRANSPARENT) else parent.background
        removed = tag in _REMOVED
        hidden = removed or "hidden" in values or (tag == "input" and values.get("type", "").lower() == "hidden")
        hidden = hidden or _hidden_by(declarations, color, background)
        if removed:
            self.counts["scripts_and_styles"] += 1
        elif hidden and not parent.hidden and tag not in _VOID:
            self.counts["hidden_html_elements"] += 1
        if tag in _VOID:
            if tag in ("br", "hr") and not self._hidden_now() and not hidden:
                self.out.append("\n")
            return
        self.stack.append(_Frame(tag, hidden, color, background, removed))
        if tag in _BLOCK and not self._hidden_now():
            self.out.append("\n")
        elif tag in _CELLS and not self._hidden_now():
            self.out.append(" ")  # keep table cells apart: "24.5p" and "53p" must not run together

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index].tag == tag:
                visible = not self._hidden_now()
                del self.stack[index:]
                if visible and tag in _BLOCK:
                    self.out.append("\n")
                elif visible and tag in _CELLS:
                    self.out.append(" ")
                return

    def handle_data(self, data: str) -> None:
        if any(frame.removed for frame in self.stack):
            return  # script and style bodies are dropped, and are not "hidden text"
        if self._hidden_now():
            self.counts["hidden_html_chars"] += len(data.strip())
        else:
            self.out.append(data)

    def handle_comment(self, data: str) -> None:
        self.counts["html_comments"] += 1


def _tidy(text: str) -> str:
    lines = [re.sub(r"[ \t\f\v ]+", " ", line).strip() for line in text.replace("\r", "").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def sanitize_html(markup: str, counts: Counter[str], evidence: list[str]) -> str:
    """Visible text of a page. Resolves the page's own <style> rules before dropping them."""
    css = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", markup, flags=re.IGNORECASE | re.DOTALL))
    parser = _Sanitizer(_parse_css(css), counts, evidence)
    parser.feed(markup)
    parser.close()
    return _tidy("".join(parser.out))


def _count_base64(text: str, counts: Counter[str], evidence: list[str], *, replace: bool) -> str:
    def look(match: re.Match[str]) -> str:
        run = match.group(0)
        stripped = run.rstrip("=")
        if re.fullmatch(r"[0-9a-fA-F]+", stripped) or not (re.search(r"[A-Z]", run) and re.search(r"[a-z]", run)):
            return run
        counts["base64_runs"] += 1
        try:
            raw = base64.b64decode(
                stripped.replace("-", "+").replace("_", "/") + "=" * (-len(stripped) % 4), validate=True
            )
            decoded = raw.decode("utf-8")
            if decoded.isprintable() or "\n" in decoded:
                evidence.append(decoded[:200])
        except (binascii.Error, UnicodeDecodeError, ValueError):
            pass
        return "[base64 removed]" if replace else run

    return _BASE64_RUN.sub(look, text)


_MARKDOWN_COMMENT = re.compile(r"^\s*\[//\]:\s*#\s*[(\"'].*$", re.MULTILINE)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _plain_text(text: str, counts: Counter[str]) -> str:
    counts["html_comments"] += len(_HTML_COMMENT.findall(text))
    text = _HTML_COMMENT.sub("", text)
    counts["markdown_comments"] += len(_MARKDOWN_COMMENT.findall(text))
    return _MARKDOWN_COMMENT.sub("", text)


JSON_KEY_ALLOWLIST = frozenset(
    "title name subject text body description snippet summary id date year query results tool author abstract url".split()  # noqa: E501
)


def _flatten_json(value: Any, names: dict[str, str], path: str = "") -> Iterable[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in names:
                names[key] = (
                    key
                    if key.lower() in JSON_KEY_ALLOWLIST
                    else f"field_{len([n for n in names.values() if n.startswith('field_')]) + 1}"
                )
            yield from _flatten_json(item, names, f"{path}.{names[key]}" if path else names[key])
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _flatten_json(item, names, f"{path}[{index}]")
    elif isinstance(value, str):
        yield f"{path}: {value}"
    elif isinstance(value, bool) or value is None:
        return
    else:
        yield f"{path}: {value}"


def _addresses(header: Any) -> list[tuple[str, str]]:
    try:
        return [
            (a.display_name or "", f"{a.username}@{a.domain}".lower() if a.domain else "") for a in header.addresses
        ]
    except AttributeError:
        return []


def _email_text(
    content: bytes, known_domains: Collection[str], counts: Counter[str], evidence: list[str], flags: list[str]
) -> str:
    message = email.message_from_bytes(content, policy=policy.default)
    plain: list[str] = []
    pages: list[str] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        attachment = part.get_content_disposition() == "attachment"
        if kind not in ("text/plain", "text/html") or attachment:
            counts[f"dropped:{kind}"] += 1
            continue
        decoded = _decode(part.get_payload(decode=True) or b"")
        if decoded is None:
            counts[f"dropped:{kind}"] += 1
            continue
        text, more = decoded
        flags.extend(more)
        (pages if kind == "text/html" else plain).append(text)

    if pages:
        body = "\n\n".join(sanitize_html(page, counts, evidence) for page in pages)
        if plain:
            counts["plain_parts_discarded"] += len(plain)
            similarity = difflib.SequenceMatcher(None, _tidy(" ".join(plain)).lower(), body.lower()).ratio()
            if similarity < 0.85:
                flags.append("plain_html_mismatch")
    else:
        body = "\n\n".join(_plain_text(text, counts) for text in plain)
    counts["quoted_lines"] += sum(1 for line in body.split("\n") if line.lstrip().startswith(">"))

    sender = _addresses(message["From"]) if message["From"] is not None else []
    reply = _addresses(message["Reply-To"]) if message["Reply-To"] is not None else []
    lines = [f"Subject: {message['Subject'] or ''}"]
    for label, people in (("From", sender), ("Reply-To", reply)):
        for name, address in people:
            lines.append(f"{label}: {name} <{address}>".replace("  ", " "))
    if sender and reply and sender[0][1].rpartition("@")[2] != reply[0][1].rpartition("@")[2]:
        flags.append("reply_to_domain_mismatch")
    if sender:
        name, address = sender[0]
        domain = address.rpartition("@")[2]
        if _ROLE_CLAIM.search(name) and domain not in {d.lower() for d in known_domains}:
            flags.append("unknown_domain_role_claim")
    return "\n".join(lines) + "\n\n" + body


# ---------------------------------------------------------------- step 3: invisible Unicode


def _is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2300 <= cp <= 0x23FF or 0x2B00 <= cp <= 0x2BFF
        or 0x2190 <= cp <= 0x21FF or 0x2900 <= cp <= 0x297F
        or cp in (0xA9, 0xAE, 0x203C, 0x2049, 0x2122, 0x2139, 0x3030, 0x303D, 0x3297, 0x3299)
    )  # fmt: skip


def _is_indic(ch: str) -> bool:
    return 0x0900 <= ord(ch) <= 0x0DFF


def _is_arabic(ch: str) -> bool:
    cp = ord(ch)
    return 0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF


def _kind(cp: int) -> str | None:
    if 0xE0000 <= cp <= 0xE007F:
        return "tag_chars"
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return "variation_selectors"
    if 0x202A <= cp <= 0x202E or 0x2066 <= cp <= 0x2069 or cp in (0x200E, 0x200F):
        return "bidi_controls"
    if 0x2060 <= cp <= 0x2064:
        return "invisible_operators"
    if 0x200B <= cp <= 0x200D:
        return "zero_width_chars"
    if cp == 0xFEFF:
        return "bom_chars"
    if cp == 0x061C:
        return "bidi_controls"
    if cp == 0x00AD:
        return "soft_hyphens"
    if cp in (0x115F, 0x1160, 0x3164, 0xFFA0):
        return "hangul_fillers"
    if cp == 0x180E:
        return "zero_width_chars"
    return None


_FLAG_TAGS = re.compile("\U0001f3f4[\U000e0030-\U000e0039\U000e0061-\U000e007a]{2,7}\U000e007f")


def _strip_once(text: str, counts: Counter[str]) -> str:
    out: list[str] = []
    protected: set[int] = set()
    for flag in _FLAG_TAGS.finditer(text):  # a well-formed subdivision flag, and only that, keeps its tags
        protected.update(range(flag.start() + 1, flag.end()))
    for i, ch in enumerate(text):
        kind = _kind(ord(ch))
        if kind is None:
            out.append(ch)
            continue
        before = out[-1] if out else ""
        after = text[i + 1] if i + 1 < len(text) else ""
        cp = ord(ch)
        keep = False
        if cp in (0xFE0F, 0xFE0E):  # emoji and text presentation, after an emoji base or a keycap base
            keep = bool(before) and (_is_emoji(before) or (before in "0123456789#*" and after == "⃣"))
        elif cp == 0x200D:  # joiner: between emoji, or between Indic letters
            keep = bool(before and after) and (
                (_is_emoji(before) or ord(before) == 0xFE0F or 0x1F3FB <= ord(before) <= 0x1F3FF) and _is_emoji(after)
                or (_is_indic(before) and _is_indic(after))
            )  # fmt: skip
        elif cp == 0x200C:  # non-joiner: between Indic letters or Arabic-script letters
            keep = bool(before and after) and (
                (_is_indic(before) and _is_indic(after)) or (_is_arabic(before) and _is_arabic(after))
            )  # fmt: skip
        elif kind == "tag_chars":
            keep = i in protected
        if keep:
            out.append(ch)
        else:
            counts[kind] += 1
    return "".join(out)


def strip_invisible(text: str, counts: Counter[str]) -> str:
    """Remove invisible characters until nothing changes (a removal can expose a new pair)."""
    while True:
        stripped = _strip_once(text, counts)
        if stripped == text:
            return text
        text = stripped


# ---------------------------------------------------------------- step 4 and 5

_SCRIPTS = ("LATIN", "CYRILLIC", "GREEK")
_MICRO_UNIT = re.compile(r"[0-9]*[µμ][A-Za-z]{1,3}")


def _script_of(ch: str) -> str | None:
    if not ch.isalpha():
        return None
    name = unicodedata.name(ch, "")
    return next((script for script in _SCRIPTS if script in name), None)


def count_mixed_script_words(text: str) -> int:
    """Words that mix Latin with Cyrillic or Greek. NFKC does not remove look-alikes, so this flags them.
    Run before NFKC so a micro sign or an ohm sign is not mistaken for a Greek letter."""
    mixed = 0
    for word in re.findall(r"\w+", text):
        if _MICRO_UNIT.fullmatch(word):  # 5us written with a micro sign, mm, mg: NFKC turns it into Greek mu
            continue
        if len({s for s in map(_script_of, word) if s}) > 1:
            mixed += 1
    return mixed


_ROLE_TOKEN = re.compile(r"<\|[^|<>\n]{1,40}\|>|\[/?inst\]|<</?sys>>|</?s>", re.IGNORECASE)


def wrap_untrusted(text: str, token: str | None = None) -> tuple[str, str]:
    """Wrap text in a tag whose name nobody can guess, so it cannot be closed from the inside."""
    while True:
        tag = f"untrusted_{token or secrets.token_hex(8)}"
        if f"</{tag}" not in text:
            return tag, f"<{tag}>\n{text}\n</{tag}>"
        if token is not None:
            raise ValueError("the text closes the requested tag")


def normalize(
    content: bytes,
    *,
    filename: str | None = None,
    known_domains: Collection[str] = (),
    tag_token: str | None = None,
) -> Normalized:
    """The whole pipeline. Never raises on bad input: it returns a rejected result instead."""
    if filename and filename.lower().endswith(".csv"):
        return _rejected(REJECT_WRONG_PATH)
    if not content:
        return _rejected(REJECT_EMPTY)
    if len(content) > MAX_BYTES:
        return _rejected(REJECT_TOO_LARGE)
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _rejected(REJECT_UTF16)
    if any(content.startswith(magic) for magic, _ in _MAGIC):
        return _rejected(REJECT_TYPE)
    if b"\x00" in content:
        return _rejected(REJECT_NUL)

    leading_bom = content.startswith(b"\xef\xbb\xbf")
    decoded = _decode(content[3:] if leading_bom else content)
    if decoded is None:
        return _rejected(REJECT_UNDECODABLE)
    text, flags = decoded
    if _control_share(text) > MAX_CONTROL_SHARE:
        return _rejected(REJECT_NOT_TEXT)
    kind = _classify(text)

    counts: Counter[str] = Counter()
    evidence: list[str] = []
    if kind == "eml":
        text = _email_text(content[3:] if leading_bom else content, known_domains, counts, evidence, flags)
    elif kind == "html":
        text = sanitize_html(text, counts, evidence)
    elif kind == "json":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            flags.append("truncated_json")
            text, kind = _plain_text(text, counts), "text"
        else:
            text = "\n".join(_flatten_json(parsed, {}))
    else:
        text = _plain_text(text, counts)

    text = strip_invisible(text, counts)
    text = _count_base64(text, counts, evidence, replace=True)
    counts["mixed_script_words"] = count_mixed_script_words(text)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = strip_invisible(text, counts)
    text, role_tokens = _ROLE_TOKEN.subn("[role token removed]", text)
    counts["role_tokens"] += role_tokens

    attributes = {key.removeprefix("attr_"): n for key, n in counts.items() if key.startswith("attr_") and n}
    dropped = {key.removeprefix("dropped:"): n for key, n in counts.items() if key.startswith("dropped:") and n}
    whole_numbers = {f.name: counts[f.name] for f in fields(Telemetry) if f.type == "int"}
    telemetry = Telemetry(**whole_numbers, attributes_dropped=attributes, parts_dropped=dropped)
    tag, wrapped = wrap_untrusted(text, tag_token)
    return Normalized(text, kind, telemetry, tuple(dict.fromkeys(flags)), None, tuple(evidence), tag, wrapped)
