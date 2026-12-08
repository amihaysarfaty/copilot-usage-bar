# Copilot Usage Bar

Shows your GitHub Copilot premium-request / AI-credit usage in the Ubuntu (GNOME) top bar, with a color that tells you whether you're on pace for the month.

```
🟢 83%
```

## Install

Run this one line:

```bash
curl -fsSL https://raw.githubusercontent.com/amihaysarfaty/copilot-usage-bar/main/install.sh | bash
```

The installer:

1. Installs any missing packages: `python3-gi`, the AppIndicator bindings, and `browser-cookie3`. It asks for sudo only if something is missing.
2. Asks for your work week: Sun–Thu (default) or Mon–Fri.
3. Finds your GitHub login in your browser automatically. Supported browsers are Chrome, Brave, Firefox, Edge, Chromium, Vivaldi, Opera and LibreWolf.
4. Sets the app to start on login, then starts it.

Before you install, log in to github.com in your browser. If no login is found, the installer asks you to paste your session cookie (see [Authentication](#authentication)).

To update, run the same command again. To uninstall:

```bash
curl -fsSL https://raw.githubusercontent.com/amihaysarfaty/copilot-usage-bar/main/install.sh | bash -s -- --uninstall
```

You can also install from a clone with `git clone https://github.com/amihaysarfaty/copilot-usage-bar && cd copilot-usage-bar && ./install.sh`.

## What it shows

Click the indicator to see:

- Used / total requests
- Pace: how far ahead or under your expected usage you are for this point in the billing cycle
- Workdays left, how many requests per workday you can still use, and the reset date
- Refresh interval, start on login, and links to the GitHub usage page and the config file

### Colors = pace

Pace = `used %` − `expected %`, where *expected* is the share of **workdays** in the billing cycle that have already passed.

| Dot | Meaning |
|-----|---------|
| 🟢 | On pace or under it (≤ 5 points ahead) |
| 🟡 | 5–15 points ahead of pace |
| 🔴 | More than 15 points ahead of pace, or the quota is used up |

## Authentication

The app reads `https://github.com/github-copilot/chat/deferred_payload.json`, the same data the GitHub Copilot settings page uses, with **your own logged-in GitHub session**. It tries these in order:

1. **Browser (automatic):** reads your github.com cookie from your browser. This uses `browser-cookie3`.
2. **Manual:** reads the `user_session` cookie from the config file. To get it, open github.com, then F12 → Application (or Storage) → Cookies → `https://github.com`, and copy the value of `user_session`.

> ⚠️ The `user_session` cookie gives full access to your GitHub account. Never share or commit it. The config file is `chmod 600`.

## Config

The config file is `~/.config/copilot-usage/config.json`. You can also open it from the indicator menu.

```json
{
  "interval_min": 5,
  "cookie": "",
  "browser": "auto",
  "workdays": ["sun", "mon", "tue", "wed", "thu"],
  "watchdog_sec": 30
}
```

| Key | Description |
|-----|-------------|
| `interval_min` | Refresh interval in minutes: 1, 5, 10, 15, 30, or 60. You can also change it from the menu. |
| `cookie` | Manual `user_session` cookie, used when no browser session works |
| `browser` | `auto` tries all supported browsers. You can also name one: `chrome`, `brave`, `firefox`, `edge`, `chromium`, `vivaldi`, `opera`, `librewolf`. |
| `workdays` | Days counted for pace and per-day math. For example `["mon","tue","wed","thu","fri"]`. |
| `watchdog_sec` | Seconds between checks that the top-bar icon is registered; the app restarts itself if it vanished. `0` disables it. |

Restart the app after editing the config: click **Quit**, then run `/usr/bin/python3 ~/.local/bin/copilot-usage-bar.py &`, or log out and back in.

## Troubleshooting

```bash
/usr/bin/python3 ~/.local/bin/copilot-usage-bar.py --once   # fetch once: shows which browser worked + raw data
```

- `⚠` in the bar, or "Not JSON - session expired?": your GitHub session is missing or expired. Log in again in your browser, or update `cookie`.
- No icon in the bar: make sure the *Ubuntu AppIndicators* GNOME extension is enabled. It's on by default on Ubuntu.

## Notes

- The data endpoint is undocumented, so it may change or break without notice.
- The bar icon is the GitHub Copilot logo, a trademark of GitHub, Inc.
