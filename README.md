# uBlock-YT-Shorts-Modular

**Hide YouTube Shorts only where you want — keep Subscriptions, Channel pages, or Search intact.**

Most community uBlock Origin filter lists for YouTube Shorts are "all or nothing": subscribing to them removes Shorts from your Homepage, but also wipes out the Shorts tab on Channel pages and hides Shorts in your Subscriptions feed.

`uBlock-YT-Shorts-Modular` splits YouTube Shorts blocking into **strictly page-scoped, toggleable modules** and **ready-to-use presets**, automatically synced from trusted MIT-licensed community lists.

- **Interactive Selector (Web UI):** https://abdulaziz-kiran.github.io/uBlock-YT-Shorts-Modular/
- **Zero extra browser extensions** (no background JS / `MutationObserver` overhead)
- **Strict SPA scope isolation** (Homepage rules never leak into Subscriptions, Channels, or Search)
- **Honest auto-updates** (lists only bump versions when active rules actually change)

---

## Quick Start (Ready-to-Use Presets)

Copy a preset URL below → open **uBlock Origin Dashboard → Filter lists → Import…** → paste → **Apply changes**.

| Preset | Hides Shorts On | Keeps Intact | Raw Subscription URL |
|---|---|---|---|
| **Home + Sidebar + Watch** *(Recommended)* | Homepage, Sidebar button, Watch page | Subscriptions, Channels, Search, Notifications | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/home-sidebar-watch.txt` |
| **Homepage Only** | Homepage | Everything else | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/home-only.txt` |
| **Homepage + Sidebar** | Homepage, Sidebar button | Subscriptions, Channels, Search, Watch | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/home-and-sidebar.txt` |
| **Keep Subs & Channels** | Homepage, Sidebar, Watch, Search, Notifications | Subscriptions, Channels | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/keep-subs-and-channels.txt` |
| **All Desktop** | All desktop views (`www.youtube.com`) | Mobile web | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/desktop-all.txt` |
| **Desktop + Mobile (All)** | Desktop + Mobile web (`m.youtube.com`) | Watch History | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/lists/all.txt` |

---

## Toggleable Atomic Modules (Mix & Match)

Want individual checkboxes inside uBlock Origin so you can turn each area on/off anytime? Paste multiple module URLs (one per line) into **Import…**, or use the [Web Selector](https://abdulaziz-kiran.github.io/uBlock-YT-Shorts-Modular/):

| Module | Scope | URL |
|---|---|---|
| `home` | Desktop Homepage (`ytd-browse[page-subtype="home"]`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/home.txt` |
| `sidebar` | Desktop Sidebar (full + mini) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/sidebar.txt` |
| `watch` | Video Watch Page (`ytd-watch-flexy` / `ytd-watch-grid`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/watch.txt` |
| `subscriptions` | Desktop Subscriptions (`ytd-browse[page-subtype="subscriptions"]`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/subscriptions.txt` |
| `channels` | Channel Pages (`ytd-browse[page-subtype="channels"]`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/channels.txt` |
| `search` | Search Results (`ytd-search`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/search.txt` |
| `notifications` | Notification Bell Dropdown | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/notifications.txt` |
| `mobile` | Mobile Web (`m.youtube.com`, all except History) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/mobile.txt` |
| `mobile-home` | Mobile Web Homepage only (`:matches-path`) | `https://raw.githubusercontent.com/Abdulaziz-kiran/uBlock-YT-Shorts-Modular/main/modules/mobile-home.txt` |

---

## Blocker Compatibility

- **uBlock Origin (Firefox, Zen, Edge, Brave, etc.):** First-class full support.
- **Brave Shields & AdGuard:** All desktop presets are compiled as flat `.txt` files using DOM-scoped CSS (`ytd-browse[page-subtype="..."]`) with structural selectors prioritized over procedural `:has-text()` rules. Most rules work out of the box; minor differences can occur on nested procedural operators (`:has(...:has-text(...))`) and mobile `:matches-path()`.
- **Note on special YouTube views:** Channel scoping targets standard channel pages (`@handle`, `/channel/`, `/c/`). Special topic/hashtag/explore feeds use different `page-subtype` attributes and are intentionally left untouched.

---

## How Automatic Updates Work

1. **Daily Sync (`scripts/sync.py` via GitHub Actions):**
   - Fetches rules from three vetted MIT-licensed upstream repositories:
     - [`gijsdev/ublock-hide-yt-shorts`](https://github.com/gijsdev/ublock-hide-yt-shorts)
     - [`i5heu/ublock-hide-yt-shorts`](https://github.com/i5heu/ublock-hide-yt-shorts)
     - [`Harren06/ublock-yt-shorts`](https://github.com/Harren06/ublock-yt-shorts)
   - Enforces fail-closed fetch thresholds (rejects HTTP/HTML errors or sudden >30% rule drops).
   - Splits compound top-level selectors (respecting quotes, brackets, parentheses, and regex literals), normalizes desktop rules to `www.youtube.com##`, and applies strict SPA DOM scopes.
   - Only bumps `Version` / `Last modified` when active rules actually change.
2. **Strict AST Validator (`scripts/validate.py`):**
   - Verifies balanced syntax, rejects numeric or scope-escaping `:upward()` targets, and guarantees no unscoped rule can leak into presets like `home-sidebar-watch.txt`.
3. **Safe Triage for Unrecognized Selectors:**
   - If an upstream introduces a brand-new, unrecognized selector, it is never blindly pushed to live lists; instead, a comment-stripped `needs-agent-triage` issue is opened for review and explicit mapping in `config/rule_overrides.json`.

---

## Local Development

```bash
python3 scripts/sync.py --offline
python3 scripts/validate.py
python3 -m unittest discover -s tests -v
```

## License & Credits

MIT License — see [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
No affiliation with Alphabet Inc., Google LLC, or YouTube.
