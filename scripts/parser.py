"""uBlock Origin cosmetic filter parser and AST safety helpers.

Zero external dependencies (Python 3 standard library only).
Handles quotes, brackets, parentheses, and regex literals (/.../) accurately.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

DANGEROUS_UPWARD_TARGETS = {
    "html",
    "body",
    "ytd-app",
    "ytd-page-manager",
    "ytd-browse",
    "ytd-watch-flexy",
    "ytd-watch-grid",
    "ytd-search",
    "ytm-app",
}

FORBIDDEN_SCRIPTLETS = ("rmnt", "ra")


@dataclass(frozen=True)
class ParsedRule:
    raw: str
    domain: str
    separator: str
    kind: str  # "cosmetic" | "exception" | "scriptlet" | "html" | "other"
    matches_path: Optional[str]
    selector: str


def _consume_regex(text: str, start: int) -> int:
    """Given text[start] == '/', advance past a JS regex literal /.../flags."""
    i = start + 1
    n = len(text)
    in_char_class = False
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "[" and not in_char_class:
            in_char_class = True
        elif ch == "]" and in_char_class:
            in_char_class = False
        elif ch == "/" and not in_char_class:
            i += 1
            while i < n and text[i].isalpha():
                i += 1
            return i
        i += 1
    return n


def _is_regex_start(text: str, idx: int) -> bool:
    """Heuristic for '/' starting a regex inside uBO procedural operators."""
    if text[idx] != "/":
        return False
    prev = text[:idx].rstrip()
    if not prev:
        return False
    return prev.endswith("(") or prev.endswith(",")


def extract_leading_matches_path(selector: str) -> Tuple[Optional[str], str]:
    """Extract a leading :matches-path(...) operator if present."""
    stripped = selector.strip()
    prefix = ":matches-path("
    if not stripped.startswith(prefix):
        return None, stripped

    i = len(prefix)
    n = len(stripped)
    depth = 1
    quote: Optional[str] = None
    in_bracket = 0

    while i < n and depth > 0:
        ch = stripped[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue
        if ch == "/" and _is_regex_start(stripped, i):
            i = _consume_regex(stripped, i)
            continue
        if ch == "[":
            in_bracket += 1
        elif ch == "]" and in_bracket > 0:
            in_bracket -= 1
        elif in_bracket == 0:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return stripped[: i + 1], stripped[i + 1 :].strip()
        i += 1

    # Unbalanced :matches-path — leave intact so validator flags it
    return None, stripped


def parse_rule_line(line: str) -> Optional[ParsedRule]:
    """Parse a single filter list line; return None for comments/blank lines."""
    raw = line.strip()
    if not raw or raw.startswith("!"):
        return None
    if raw.startswith("[") and raw.endswith("]"):
        # Adblock header like [uBlock Origin]
        return None

    for sep, kind in (
        ("##+js(", "scriptlet"),
        ("#@#", "exception"),
        ("##^", "html"),
        ("##", "cosmetic"),
    ):
        idx = raw.find(sep)
        if idx != -1:
            domain = raw[:idx].strip()
            if kind == "scriptlet":
                body = raw[idx + 2 :].strip()  # keep +js(...)
                return ParsedRule(raw, domain, "##", kind, None, body)
            body = raw[idx + len(sep) :].strip()
            matches_path, selector = (
                extract_leading_matches_path(body)
                if kind == "cosmetic"
                else (None, body)
            )
            return ParsedRule(raw, domain, sep, kind, matches_path, selector)

    return ParsedRule(raw, "", "", "other", None, raw)


def split_top_level_selectors(selector: str) -> List[str]:
    """Split a CSS/uBO selector list on top-level commas only.

    Respects (), [], "", '', and /regex/ literals.
    """
    parts: List[str] = []
    buf: List[str] = []
    paren_depth = 0
    bracket_depth = 0
    quote: Optional[str] = None
    i = 0
    n = len(selector)

    while i < n:
        ch = selector[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(selector[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            i += 1
            continue

        if ch == "/" and paren_depth > 0 and _is_regex_start(selector, i):
            end = _consume_regex(selector, i)
            buf.append(selector[i:end])
            i = end
            continue

        if ch == "[":
            bracket_depth += 1
            buf.append(ch)
        elif ch == "]" and bracket_depth > 0:
            bracket_depth -= 1
            buf.append(ch)
        elif ch == "(" and bracket_depth == 0:
            paren_depth += 1
            buf.append(ch)
        elif ch == ")" and bracket_depth == 0 and paren_depth > 0:
            paren_depth -= 1
            buf.append(ch)
        elif ch == "," and paren_depth == 0 and bracket_depth == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def check_balanced(selector: str) -> List[str]:
    """Return syntax error messages if quotes, brackets, or parens are unbalanced."""
    errors: List[str] = []
    paren_depth = 0
    bracket_depth = 0
    quote: Optional[str] = None
    i = 0
    n = len(selector)

    while i < n:
        ch = selector[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue

        if ch == "/" and paren_depth > 0 and _is_regex_start(selector, i):
            i = _consume_regex(selector, i)
            continue

        if ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
            if bracket_depth < 0:
                errors.append("Unmatched closing ']'")
                return errors
        elif ch == "(" and bracket_depth == 0:
            paren_depth += 1
        elif ch == ")" and bracket_depth == 0:
            paren_depth -= 1
            if paren_depth < 0:
                errors.append("Unmatched closing ')'")
                return errors
        i += 1

    if quote:
        errors.append(f"Unclosed quote {quote}")
    if paren_depth != 0:
        errors.append(f"Unbalanced parentheses (depth={paren_depth})")
    if bracket_depth != 0:
        errors.append(f"Unbalanced brackets (depth={bracket_depth})")
    return errors


def extract_upward_targets(selector: str) -> List[str]:
    """Extract all arguments passed to :upward(...)."""
    targets: List[str] = []
    token = ":upward("
    start = 0
    n = len(selector)
    while True:
        idx = selector.find(token, start)
        if idx == -1:
            break
        i = idx + len(token)
        depth = 1
        quote: Optional[str] = None
        buf: List[str] = []
        while i < n and depth > 0:
            ch = selector[i]
            if quote:
                buf.append(ch)
                if ch == "\\" and i + 1 < n:
                    buf.append(selector[i + 1])
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue
            if ch in ('"', "'"):
                quote = ch
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth -= 1
                if depth > 0:
                    buf.append(ch)
            else:
                buf.append(ch)
            i += 1
        targets.append("".join(buf).strip())
        start = i
    return targets


def check_upward_safety(selector: str) -> List[str]:
    """Reject numeric :upward(n) and targets that can climb outside page scopes."""
    errors: List[str] = []
    for target in extract_upward_targets(selector):
        if not target:
            errors.append("Empty :upward() target")
            continue
        if re.fullmatch(r"\d+", target):
            errors.append(f"Numeric :upward({target}) is forbidden for scope safety")
            continue
        base_tag = re.split(r"[\s.#:\[]", target, maxsplit=1)[0].lower()
        if base_tag in DANGEROUS_UPWARD_TARGETS:
            errors.append(
                f"Unsafe :upward({target}) target '{base_tag}' can escape page scope"
            )
    return errors


def has_embedded_matches_path(selector: str) -> bool:
    """Return True if :matches-path( appears anywhere inside the selector body."""
    return ":matches-path(" in selector


def normalize_rule_key(domain: str, selector: str) -> str:
    """Create a canonical normalized key for rule overrides and deduplication."""
    norm_domain = domain.strip().lower()
    norm_sel = re.sub(r"\s+", " ", selector.strip())
    return f"{norm_domain}##{norm_sel}"


def rule_signature(domain: str, selector: str) -> str:
    """Stable short SHA-256 signature for tracking unknown upstream rules."""
    key = normalize_rule_key(domain, selector)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
