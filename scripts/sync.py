#!/usr/bin/env python3
"""Fetch upstream YouTube Shorts uBlock lists, classify into modular files,
compile ready-to-use preset lists, and generate docs/manifest.json.

Fail-closed guarantees:
- Rejects non-200, HTML, empty, or severely shrunken upstream payloads.
- Preserves existing Version / Last modified headers when rule bodies are unchanged.
- Never silently drops unknown upstream rules into live modules; logs them cleanly
  (comment-stripped) to state/unknown_rules.json for agent triage.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from parser import (  # noqa: E402
    ParsedRule,
    check_balanced,
    check_upward_safety,
    normalize_rule_key,
    parse_rule_line,
    rule_signature,
    split_top_level_selectors,
)

MOBILE_ONLY_TOKENS = (
    "ytm-reel-shelf-renderer",
    "ytm-pivot-bar-item-renderer",
    "ytm-video-with-context-renderer",
    "ytm-chip-cloud-chip-renderer",
    "ytm-thumbnail-overlay-time-status-renderer",
    "ytm-rich-section-renderer",
    ".big-shorts-singleton",
    ".pivot-shorts",
)

MOBILE_HOME_PREFIX = ":matches-path(/^\\/(\\?.*)?$/)"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def count_cosmetic_rules(text: str) -> int:
    count = 0
    for line in text.splitlines():
        parsed = parse_rule_line(line)
        if parsed and parsed.kind == "cosmetic":
            count += 1
    return count


def fetch_upstream(
    upstream: dict,
    cache_dir: Path,
    offline: bool,
    max_drop_ratio: float,
    timeout: int = 20,
) -> str:
    cache_path = cache_dir / f"{upstream['id']}.txt"
    cached_text = cache_path.read_text(encoding="utf-8") if cache_path.exists() else None

    if offline:
        if cached_text is None:
            raise RuntimeError(
                f"Offline mode requested but cache missing for '{upstream['id']}': {cache_path}"
            )
        return cached_text

    req = urllib.request.Request(
        upstream["url"],
        headers={"User-Agent": "uBlock-YT-Shorts-Modular/1.0 (+https://github.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            content_type = (resp.headers.get("Content-Type") or "").lower()
            raw_bytes = resp.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Failed to fetch upstream '{upstream['id']}': {exc}") from exc

    if status != 200:
        raise RuntimeError(f"Upstream '{upstream['id']}' returned HTTP {status}")
    if "html" in content_type:
        raise RuntimeError(
            f"Upstream '{upstream['id']}' returned unexpected HTML Content-Type: {content_type}"
        )

    text = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
    lower_head = text[:500].lstrip().lower()
    if lower_head.startswith("<!doctype html") or lower_head.startswith("<html"):
        raise RuntimeError(f"Upstream '{upstream['id']}' body looks like HTML")

    new_count = count_cosmetic_rules(text)
    min_rules = int(upstream.get("min_rules", 5))
    if new_count < min_rules:
        raise RuntimeError(
            f"Upstream '{upstream['id']}' has only {new_count} rules (min_rules={min_rules}); aborting fail-closed."
        )

    if cached_text is not None:
        old_count = count_cosmetic_rules(cached_text)
        if old_count > 0 and new_count < old_count * (1.0 - max_drop_ratio):
            raise RuntimeError(
                f"Upstream '{upstream['id']}' rule count dropped sharply ({old_count} -> {new_count}); aborting fail-closed."
            )

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(text.rstrip() + "\n", encoding="utf-8")
    return text


def is_mobile_selector(domain: str, selector: str) -> bool:
    if domain.lower() == "m.youtube.com":
        return True
    return any(tok in selector for tok in MOBILE_ONLY_TOKENS)


def classify_desktop_selector(selector: str) -> Optional[List[str]]:
    """Deterministically map a single top-level desktop selector to target modules.

    Returns None when the rule is unrecognized and needs agent triage.
    """
    sel = selector.strip()
    lower = sel.lower()

    # Global desktop UI elements (not page-specific)
    if "ytd-guide-entry-renderer" in sel or "ytd-mini-guide-entry-renderer" in sel:
        return ["sidebar"]

    if "ytd-notification-renderer" in sel:
        return ["notifications"]

    # Channel Shorts tab
    if "yt-tab-shape" in sel or "tp-yt-paper-tab" in sel:
        return ["channels"]

    # Explicit search rules
    if sel.startswith("ytd-search "):
        return ["search"]

    # Explicit watch remix / watch page rules
    if "remix" in lower or sel.startswith("ytd-watch-flexy ") or sel.startswith("ytd-watch-grid "):
        return ["watch"]

    # Filter chips (homepage + search only — never watch/channels)
    if "yt-chip-cloud-chip-renderer" in sel:
        return ["home", "search"]

    # Search grid shelves (used in search; watch has its own explicit base rules)
    if "grid-shelf-view-model" in sel:
        return ["search"]

    # Generic rich feed shelves / items (appear on home, subscriptions, channels)
    if any(
        tok in sel
        for tok in (
            "ytd-rich-shelf-renderer",
            "ytd-rich-section-renderer",
            "ytd-rich-item-renderer",
        )
    ):
        return ["home", "subscriptions", "channels"]

    # Generic reel shelves (appear across home, subs, channels, search, watch)
    if "ytd-reel-shelf-renderer" in sel:
        return ["home", "subscriptions", "channels", "search", "watch"]

    # Generic video list items (search results, subscriptions list view, channel search)
    if "ytd-video-renderer" in sel:
        return ["search", "subscriptions", "channels"]

    return None


def is_known_history_exclusion(matches_path: Optional[str]) -> bool:
    """Return True if :matches-path(...) is the standard upstream history exclusion."""
    if not matches_path:
        return True
    compact = matches_path.replace(" ", "")
    return compact in (
        r":matches-path(/^(?!\/feed\/history).*$/)",
        r":matches-path(/^(?!\/feed\/history).*/)",
    )


def scope_desktop_selector(selector: str, scopes: Sequence[str]) -> List[str]:
    """Prefix a desktop selector with each module scope unless already scoped."""
    sel = selector.strip()
    if not scopes:
        return [f"www.youtube.com##{sel}"]

    if any(sel == sc or sel.startswith(f"{sc} ") for sc in scopes):
        return [f"www.youtube.com##{sel}"]

    return [f"www.youtube.com##{scope} {sel}" for scope in scopes]


def classify_mobile_rule(
    selector: str, matches_path: Optional[str]
) -> Dict[str, List[str]]:
    """Map a single mobile selector to 'mobile' and optionally 'mobile-home'."""
    sel = selector.strip()
    lower = sel.lower()
    result: Dict[str, List[str]] = {"mobile": [], "mobile-home": []}

    # Full mobile rule preserves history exclusion if upstream had one
    prefix = matches_path if matches_path else ""
    result["mobile"].append(f"m.youtube.com##{prefix}{sel}")

    # Mobile homepage subset: exclude channel tabs, bottom nav, search-only, and remixes
    non_home_markers = (
        "yt-tab-shape",
        "ytm-pivot-bar-item-renderer",
        "grid-shelf-view-model",
        "big-shorts-singleton",
        "remix",
    )
    if not any(m in lower for m in non_home_markers):
        result["mobile-home"].append(f"m.youtube.com##{MOBILE_HOME_PREFIX}{sel}")

    return result


def read_existing_header_and_hash(path: Path) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (version, last_modified, body_sha256) from an existing list file."""
    if not path.exists():
        return None, None, None
    version = None
    last_mod = None
    body_lines: List[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("! Version:"):
            version = line.split(":", 1)[1].strip()
        elif line.startswith("! Last modified:"):
            last_mod = line.split(":", 1)[1].strip()
        elif not line.startswith("!") and line.strip():
            body_lines.append(line.strip())
    digest = hashlib.sha256("\n".join(body_lines).encode("utf-8")).hexdigest()
    return version, last_mod, digest


def render_filter_file(
    path: Path,
    title: str,
    description: str,
    repo: str,
    expires: str,
    sections: List[Tuple[str, List[str]]],
    now_utc: dt.datetime,
) -> bool:
    """Write a filter file only if its active rules changed (no fake bumps).

    Returns True if the file was created or updated.
    """
    active_rules: List[str] = []
    for _, rules in sections:
        active_rules.extend(rules)
    new_digest = hashlib.sha256("\n".join(active_rules).encode("utf-8")).hexdigest()

    old_ver, old_mod, old_digest = read_existing_header_and_hash(path)
    if old_digest == new_digest and path.exists():
        return False

    version = now_utc.strftime("%Y.%m.%d")
    if old_ver == version:
        # Same-day real rule change -> bump patch suffix
        version = f"{version}.1"
    elif old_ver and old_ver.startswith(f"{version}."):
        try:
            patch = int(old_ver.rsplit(".", 1)[1]) + 1
            version = f"{version}.{patch}"
        except ValueError:
            version = f"{version}.1"
    last_mod = now_utc.strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        f"! Title: {title}",
        f"! Description: {description}",
        f"! Version: {version}",
        f"! Last modified: {last_mod}",
        f"! Expires: {expires}",
        f"! Homepage: https://github.com/{repo}",
        f"! License: https://github.com/{repo}/blob/main/LICENSE",
        "",
    ]
    for section_title, rules in sections:
        if not rules:
            continue
        lines.append(f"! === {section_title} ===")
        lines.extend(rules)
        lines.append("")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return True


def dedupe_preserve_order(items: Sequence[str]) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def build_all(
    root: Path = ROOT,
    offline: bool = False,
    now_utc: Optional[dt.datetime] = None,
) -> dict:
    now = now_utc or dt.datetime.now(dt.timezone.utc)
    upstreams_cfg = load_json(root / "config" / "upstreams.json")
    modules_cfg = load_json(root / "config" / "modules.json")
    presets_cfg = load_json(root / "config" / "presets.json")
    overrides_cfg = load_json(root / "config" / "rule_overrides.json")

    repo = modules_cfg["repo"]
    branch = modules_cfg["branch"]
    expires = modules_cfg["expires"]
    module_defs: Dict[str, dict] = modules_cfg["modules"]
    overrides: Dict[str, List[str]] = overrides_cfg.get("overrides", {})

    # Seed each module with its structural base rules
    module_rules: Dict[str, List[str]] = {
        mod_id: list(mod_def.get("base_rules", []))
        for mod_id, mod_def in module_defs.items()
    }

    unknown_by_sig: Dict[str, dict] = {}
    upstream_stats: List[dict] = []
    cache_dir = root / "upstream-cache"
    max_drop = float(upstreams_cfg.get("max_rule_drop_ratio", 0.30))

    for upstream in upstreams_cfg["upstreams"]:
        text = fetch_upstream(upstream, cache_dir, offline=offline, max_drop_ratio=max_drop)
        parsed_count = 0
        for line in text.splitlines():
            parsed: Optional[ParsedRule] = parse_rule_line(line)
            if not parsed or parsed.kind != "cosmetic":
                continue

            # Reject unsupported or non-YouTube domains
            domains = [d.strip().lower() for d in parsed.domain.split(",") if d.strip()]
            if not domains or not any(d.endswith("youtube.com") for d in domains):
                continue

            parts = split_top_level_selectors(parsed.selector)
            for part in parts:
                mobile = is_mobile_selector(parsed.domain, part)
                norm_domain = "m.youtube.com" if mobile else "www.youtube.com"
                override_key = normalize_rule_key(norm_domain, part)
                raw_override_key = normalize_rule_key(parsed.domain, part)
                explicit_targets = overrides.get(override_key) or overrides.get(raw_override_key)

                # Explicit ignore must short-circuit before syntax/upward triage to avoid infinite issue loops
                if explicit_targets == ["ignore"]:
                    continue

                if check_balanced(part) or check_upward_safety(part):
                    # Skip malformed or unsafe upward rules and flag for triage
                    sig = rule_signature(norm_domain, part)
                    unknown_by_sig.setdefault(
                        sig,
                        {
                            "signature": sig,
                            "domain": norm_domain,
                            "selector": part,
                            "reason": "syntax_or_unsafe_upward",
                            "sources": [],
                        },
                    )
                    if upstream["id"] not in unknown_by_sig[sig]["sources"]:
                        unknown_by_sig[sig]["sources"].append(upstream["id"])
                    continue

                parsed_count += 1

                if explicit_targets is not None:
                    for mod_id in explicit_targets:
                        if mod_id not in module_defs:
                            raise ValueError(
                                f"Unknown module '{mod_id}' in rule_overrides.json for {override_key}"
                            )
                        target_is_mobile = module_defs[mod_id]["platform"] == "mobile"
                        if target_is_mobile:
                            prefix = (
                                MOBILE_HOME_PREFIX
                                if mod_id == "mobile-home"
                                else (parsed.matches_path or "")
                            )
                            module_rules[mod_id].append(f"m.youtube.com##{prefix}{part}")
                        else:
                            module_rules[mod_id].extend(
                                scope_desktop_selector(part, module_defs[mod_id].get("scopes", []))
                            )
                    continue

                if mobile:
                    mapped = classify_mobile_rule(part, parsed.matches_path)
                    for mod_id, rules in mapped.items():
                        module_rules[mod_id].extend(rules)
                else:
                    # Do not blindly strip non-history page-specific :matches-path() on desktop
                    if parsed.matches_path and not is_known_history_exclusion(parsed.matches_path):
                        sig = rule_signature(norm_domain, f"{parsed.matches_path}{part}")
                        unknown_by_sig.setdefault(
                            sig,
                            {
                                "signature": sig,
                                "domain": norm_domain,
                                "selector": f"{parsed.matches_path}{part}",
                                "reason": "scoped_matches_path",
                                "sources": [],
                            },
                        )
                        if upstream["id"] not in unknown_by_sig[sig]["sources"]:
                            unknown_by_sig[sig]["sources"].append(upstream["id"])
                        continue

                    targets = classify_desktop_selector(part)
                    if not targets:
                        sig = rule_signature(norm_domain, part)
                        unknown_by_sig.setdefault(
                            sig,
                            {
                                "signature": sig,
                                "domain": norm_domain,
                                "selector": part,
                                "reason": "unclassified",
                                "sources": [],
                            },
                        )
                        if upstream["id"] not in unknown_by_sig[sig]["sources"]:
                            unknown_by_sig[sig]["sources"].append(upstream["id"])
                        continue

                    for mod_id in targets:
                        module_rules[mod_id].extend(
                            scope_desktop_selector(part, module_defs[mod_id].get("scopes", []))
                        )

        upstream_stats.append(
            {
                "id": upstream["id"],
                "repo": upstream["repo"],
                "parsed_selectors": parsed_count,
            }
        )

    # Deduplicate and sort deterministically (keeping base_rules order first, then sorted upstream additions)
    changed_files: List[str] = []
    final_modules: Dict[str, List[str]] = {}
    for mod_id, mod_def in module_defs.items():
        base = dedupe_preserve_order(mod_def.get("base_rules", []))
        base_set = set(base)
        extras = sorted(set(r for r in module_rules[mod_id] if r not in base_set))
        combined = base + extras
        final_modules[mod_id] = combined

        mod_path = root / "modules" / f"{mod_id}.txt"
        if render_filter_file(
            path=mod_path,
            title=mod_def["title"],
            description=mod_def["description"],
            repo=repo,
            expires=expires,
            sections=[(mod_def["short_name"], combined)],
            now_utc=now,
        ):
            changed_files.append(f"modules/{mod_id}.txt")

    # Compile flat preset lists
    preset_manifest: List[dict] = []
    for preset in presets_cfg["presets"]:
        sections: List[Tuple[str, List[str]]] = []
        seen_in_preset: Set[str] = set()
        total_rules = 0
        for mod_id in preset["modules"]:
            mod_def = module_defs[mod_id]
            deduped_mod_rules = [r for r in final_modules[mod_id] if r not in seen_in_preset]
            seen_in_preset.update(deduped_mod_rules)
            total_rules += len(deduped_mod_rules)
            sections.append((mod_def["short_name"], deduped_mod_rules))

        list_path = root / "lists" / f"{preset['id']}.txt"
        if render_filter_file(
            path=list_path,
            title=preset["title"],
            description=preset["description"],
            repo=repo,
            expires=expires,
            sections=sections,
            now_utc=now,
        ):
            changed_files.append(f"lists/{preset['id']}.txt")

        preset_manifest.append(
            {
                "id": preset["id"],
                "title": preset["title"],
                "short_name": preset["short_name"],
                "badge": preset.get("badge", ""),
                "description": preset["description"],
                "modules": preset["modules"],
                "rule_count": total_rules,
                "raw_url": f"https://raw.githubusercontent.com/{repo}/{branch}/lists/{preset['id']}.txt",
            }
        )

    # Write comment-stripped unknown rules report (deterministic)
    unknown_list = sorted(unknown_by_sig.values(), key=lambda x: x["signature"])
    for item in unknown_list:
        item["sources"].sort()
    state_path = root / "state" / "unknown_rules.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_payload = json.dumps({"unknown_rules": unknown_list}, indent=2, sort_keys=False) + "\n"
    if not state_path.exists() or state_path.read_text(encoding="utf-8") != state_payload:
        state_path.write_text(state_payload, encoding="utf-8")
        changed_files.append("state/unknown_rules.json")

    # Write docs/manifest.json for the static GitHub Pages selector
    module_manifest = [
        {
            "id": mod_id,
            "title": mod_def["title"],
            "short_name": mod_def["short_name"],
            "description": mod_def["description"],
            "platform": mod_def["platform"],
            "rule_count": len(final_modules[mod_id]),
            "raw_url": f"https://raw.githubusercontent.com/{repo}/{branch}/modules/{mod_id}.txt",
            "rules": final_modules[mod_id],
        }
        for mod_id, mod_def in module_defs.items()
    ]
    manifest = {
        "repo": repo,
        "branch": branch,
        "upstreams": upstream_stats,
        "presets": preset_manifest,
        "modules": module_manifest,
    }
    manifest_path = root / "docs" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    if not manifest_path.exists() or manifest_path.read_text(encoding="utf-8") != manifest_text:
        manifest_path.write_text(manifest_text, encoding="utf-8")
        changed_files.append("docs/manifest.json")

    return {
        "changed_files": changed_files,
        "unknown_count": len(unknown_list),
        "unknown_rules": unknown_list,
        "upstreams": upstream_stats,
        "module_counts": {k: len(v) for k, v in final_modules.items()},
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Sync and compile modular YouTube Shorts uBlock lists.")
    ap.add_argument("--offline", action="store_true", help="Read from upstream-cache/ instead of network.")
    ap.add_argument("--github-output", type=Path, help="Optional GITHUB_OUTPUT file path.")
    args = ap.parse_args(argv)

    result = build_all(ROOT, offline=args.offline)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"changed={'true' if result['changed_files'] else 'false'}\n")
            fh.write(f"unknown_count={result['unknown_count']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
