#!/usr/bin/env python3
"""Strict AST-based validator for modules/*.txt and lists/*.txt.

Guarantees:
- Valid uBlock Origin syntax (balanced quotes/brackets/parens, no forbidden scriptlets).
- Strict domain normalization (www.youtube.com for desktop, m.youtube.com for mobile; never bare youtube.com).
- Strict SPA scope enforcement (prevents homepage rules leaking into subscriptions/channels/search).
- No numeric or scope-escaping :upward() targets.
- No duplicate active rules within any file.
- Preset isolation checks on active rules only (never false-positives on comments).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from parser import (  # noqa: E402
    FORBIDDEN_SCRIPTLETS,
    check_balanced,
    check_upward_safety,
    has_embedded_matches_path,
    parse_rule_line,
    split_top_level_selectors,
)

MUST_BE_SCOPED_ROOTS = (
    "ytd-rich-section-renderer",
    "ytd-rich-shelf-renderer",
    "ytd-reel-shelf-renderer",
    "ytd-rich-item-renderer",
    "ytd-video-renderer",
    "yt-tab-shape",
    "tp-yt-paper-tab",
    "yt-chip-cloud-chip-renderer",
    "grid-shelf-view-model",
    "ytd-compact-video-renderer",
    "yt-lockup-view-model",
    "a.ytp-videowall-still",
    ".ytp-videowall-still",
)


def validate_repo(root: Path = ROOT) -> List[str]:
    errors: List[str] = []
    modules_cfg = json.loads((root / "config" / "modules.json").read_text(encoding="utf-8"))
    presets_cfg = json.loads((root / "config" / "presets.json").read_text(encoding="utf-8"))
    module_defs: Dict[str, dict] = modules_cfg["modules"]

    # 1. Validate every atomic module
    for mod_id, mod_def in module_defs.items():
        path = root / "modules" / f"{mod_id}.txt"
        if not path.exists():
            errors.append(f"Missing module file: {path}")
            continue

        expected_domain = mod_def["domain"]
        scopes = mod_def.get("scopes", [])
        allowed_roots = mod_def.get("allowed_root_prefixes", [])
        is_mobile = mod_def["platform"] == "mobile"

        seen: Set[str] = set()
        active_count = 0

        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            parsed = parse_rule_line(line)
            if not parsed:
                continue
            active_count += 1

            loc = f"modules/{mod_id}.txt:{lineno}"
            if parsed.kind == "scriptlet":
                for bad in FORBIDDEN_SCRIPTLETS:
                    if f"+js({bad}" in parsed.selector:
                        errors.append(f"{loc}: Forbidden broken scriptlet '+js({bad})'")
                errors.append(f"{loc}: Unexpected scriptlet rule in cosmetic module")
                continue
            if parsed.kind != "cosmetic":
                errors.append(f"{loc}: Unsupported rule kind '{parsed.kind}'")
                continue

            if parsed.raw in seen:
                errors.append(f"{loc}: Duplicate rule '{parsed.raw}'")
            seen.add(parsed.raw)

            if parsed.domain != expected_domain:
                errors.append(
                    f"{loc}: Expected domain '{expected_domain}', got '{parsed.domain}'"
                )

            if not parsed.selector:
                errors.append(f"{loc}: Empty selector")
                continue

            if parsed.matches_path and not is_mobile:
                errors.append(
                    f"{loc}: Desktop module must use DOM scope, not :matches-path()"
                )

            if has_embedded_matches_path(parsed.selector):
                errors.append(f"{loc}: Misplaced :matches-path() inside selector body")

            for err in check_balanced(parsed.selector):
                errors.append(f"{loc}: {err}")

            for err in check_upward_safety(parsed.selector):
                errors.append(f"{loc}: {err}")

            parts = split_top_level_selectors(parsed.selector)
            if len(parts) > 1:
                errors.append(
                    f"{loc}: Compound top-level comma selector must be split into separate lines"
                )

            # Enforce strict scoping
            if scopes:
                if is_mobile:
                    if not parsed.matches_path or parsed.matches_path not in scopes:
                        errors.append(
                            f"{loc}: Mobile-scoped rule must start with one of {scopes}"
                        )
                else:
                    if not any(
                        parsed.selector == sc or parsed.selector.startswith(f"{sc} ")
                        for sc in scopes
                    ):
                        errors.append(
                            f"{loc}: Selector must start with module scope {scopes}, got '{parsed.selector}'"
                        )
            elif allowed_roots:
                if not any(parsed.selector.startswith(root_p) for root_p in allowed_roots):
                    errors.append(
                        f"{loc}: Global module rule must start with one of {allowed_roots}, got '{parsed.selector}'"
                    )

        if active_count == 0:
            errors.append(f"modules/{mod_id}.txt: Contains zero active rules")

    # 2. Validate every compiled preset list
    for preset in presets_cfg["presets"]:
        path = root / "lists" / f"{preset['id']}.txt"
        if not path.exists():
            errors.append(f"Missing preset file: {path}")
            continue

        forbidden_tokens = preset.get("forbidden_tokens", [])
        seen = set()
        active_count = 0

        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            parsed = parse_rule_line(line)
            if not parsed:
                continue
            active_count += 1
            loc = f"lists/{preset['id']}.txt:{lineno}"

            if parsed.kind != "cosmetic":
                errors.append(f"{loc}: Non-cosmetic rule '{parsed.raw}'")
                continue

            if parsed.raw in seen:
                errors.append(f"{loc}: Duplicate rule '{parsed.raw}'")
            seen.add(parsed.raw)

            if parsed.domain not in ("www.youtube.com", "m.youtube.com"):
                errors.append(f"{loc}: Unnormalized domain '{parsed.domain}'")

            if has_embedded_matches_path(parsed.selector):
                errors.append(f"{loc}: Misplaced :matches-path() inside selector body")

            for err in check_balanced(parsed.selector):
                errors.append(f"{loc}: {err}")

            for err in check_upward_safety(parsed.selector):
                errors.append(f"{loc}: {err}")

            if parsed.domain == "www.youtube.com":
                if parsed.matches_path:
                    errors.append(f"{loc}: Desktop rule in preset uses :matches-path()")
                for unscoped_root in MUST_BE_SCOPED_ROOTS:
                    if parsed.selector.startswith(unscoped_root):
                        errors.append(
                            f"{loc}: Unscoped desktop selector '{parsed.selector}' leaks across YouTube views"
                        )

            for tok in forbidden_tokens:
                if tok in parsed.raw:
                    errors.append(
                        f"{loc}: Preset '{preset['id']}' contains forbidden token '{tok}' in active rule '{parsed.raw}'"
                    )

        if active_count == 0:
            errors.append(f"lists/{preset['id']}.txt: Contains zero active rules")

    return errors


def main() -> int:
    errors = validate_repo(ROOT)
    if errors:
        print(f"VALIDATION FAILED ({len(errors)} error(s)):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("VALIDATION PASSED: all modules and preset lists are syntactically valid and scope-isolated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
