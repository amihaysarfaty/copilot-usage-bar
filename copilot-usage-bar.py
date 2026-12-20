#!/usr/bin/python3
"""
Copilot Usage Bar - shows GitHub Copilot AI-credit usage in the Ubuntu top bar.

Data source: https://github.com/github-copilot/chat/deferred_payload.json
(undocumented GitHub endpoint, read with your own logged-in GitHub session).

Auth (tried in order):
  1. Cookie read automatically from your browser ("browser" in config: "auto" tries
     common browsers, or name one, e.g. "brave"; needs: browser-cookie3)
  2. "cookie" value in ~/.config/copilot-usage/config.json

Icon: ~/.local/share/copilot-usage/copilot-usage-icon.png
Pace / per-day math counts work days only ("workdays" in config, default Sun-Thu).
Dot color reflects pace (used% vs. expected% for elapsed workdays):
  green = on/under pace, yellow = >5% ahead, red = >15% ahead or quota used up.
"""
import json
import os
import subprocess
import sys
import threading
import urllib.request
import urllib.error
import webbrowser
from datetime import datetime, timezone, timedelta

import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except (ValueError, ImportError):
    gi.require_version("AppIndicator3", "0.1")
    from gi.repository import AppIndicator3 as AppIndicator
from gi.repository import Gtk, GLib, Gio

APP_ID = "copilot-usage-bar"
DATA_URL = "https://github.com/github-copilot/chat/deferred_payload.json"
SETTINGS_URL = "https://github.com/settings/copilot/features"
CONFIG_DIR = os.path.expanduser("~/.config/copilot-usage")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
AUTOSTART_FILE = os.path.expanduser(f"~/.config/autostart/{APP_ID}.desktop")
ICON_DIR = os.path.expanduser("~/.local/share/copilot-usage")
ICON_NAME = "copilot-usage-icon"            # file: ICON_DIR/copilot-usage-icon.png
FALLBACK_ICON = "utilities-system-monitor"
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]   # index == datetime.weekday()
INTERVALS = [1, 5, 10, 15, 30, 60]          # minutes
WARN_PCT, CRIT_PCT = 75, 90                 # fallback when pace can't be computed
PACE_WARN, PACE_CRIT = 5, 15                # % points ahead of pace -> yellow / red
TIMEOUT_SEC = 15

DEFAULT_CONFIG = {
    "interval_min": 5,
    "cookie": "",
    "browser": "auto",
    "workdays": ["sun", "mon", "tue", "wed", "thu"],
    "watchdog_sec": 30,     # 0 disables; re-launches the app if the top-bar icon vanished
}
WATCHER = ("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher")
WATCHDOG_STRIKES = 2        # consecutive "not registered" checks before restarting
# "auto" tries these (browser-cookie3 loader names) until one has a working GitHub session
AUTO_BROWSERS = ["chrome", "brave", "firefox", "edge", "chromium", "vivaldi", "opera", "librewolf"]


# ---------------- config ----------------
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE) as f:
            loaded = json.load(f)
        cfg.update(loaded)
        if DEFAULT_CONFIG.keys() - loaded.keys():   # expose newly added settings
            save_config(cfg)
    except FileNotFoundError:
        save_config(cfg)
    except Exception as e:
        print(f"config error: {e}", file=sys.stderr)
    if cfg.get("interval_min") not in INTERVALS:
        cfg["interval_min"] = 5
    return cfg


def parse_workdays(names):
    """["sun", "Mon", ...] -> {6, 0, ...}; falls back to the default on bad input."""
    try:
        days = {DAY_NAMES.index(str(n).strip().lower()[:3]) for n in names}
    except (ValueError, TypeError):
        print(f"bad 'workdays' in config: {names!r}, using default", file=sys.stderr)
        days = set()
    return days or {DAY_NAMES.index(n) for n in DEFAULT_CONFIG["workdays"]}


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(CONFIG_FILE, 0o600)  # may contain a session cookie


# ---------------- autostart ----------------
def autostart_enabled():
    return os.path.exists(AUTOSTART_FILE)


def set_autostart(on):
    if on:
        os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
        with open(AUTOSTART_FILE, "w") as f:
            f.write(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Copilot Usage Bar\n"
                f"Exec=/usr/bin/python3 {os.path.abspath(__file__)}\n"
                f"Icon={os.path.join(ICON_DIR, ICON_NAME + '.png')}\n"
                "X-GNOME-Autostart-enabled=true\n"
                "X-GNOME-Autostart-Delay=10\n"
            )
    elif autostart_enabled():
        os.remove(AUTOSTART_FILE)


# ---------------- data ----------------
_last_good = None   # cookie source that worked last time; tried first


def cookie_candidates(cfg):
    """Yield (source, Cookie header) pairs to try, most likely first."""
    want = cfg.get("browser", "auto")
    names = AUTO_BROWSERS if want == "auto" else [want]
    if _last_good in names:
        names = [_last_good] + [n for n in names if n != _last_good]
    try:
        import browser_cookie3
    except ImportError:
        browser_cookie3, names = None, []
    for name in names:
        try:
            jar = getattr(browser_cookie3, name)(domain_name="github.com")
        except Exception as e:                  # browser not installed / locked keyring / ...
            if want != "auto":
                print(f"browser cookie read failed ({name}): {e}", file=sys.stderr)
            continue
        parts = [f"{c.name}={c.value}" for c in jar if c.domain.endswith("github.com")]
        if any(p.startswith("user_session=") for p in parts):
            yield name, "; ".join(parts)
    c = cfg.get("cookie", "").strip()
    if c:
        yield "config", c if "=" in c else f"user_session={c}"


def _get_json(cookie):
    req = urllib.request.Request(DATA_URL, headers={
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "Cookie": cookie,
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) copilot-usage-bar",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as r:
            if "json" not in r.headers.get("Content-Type", ""):
                raise RuntimeError("Not JSON - session expired?")
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise RuntimeError(f"Session invalid or expired (HTTP {e.code})")
        raise RuntimeError(f"HTTP {e.code}")
    except urllib.error.URLError as e:
        raise ConnectionError(f"Network: {e.reason}")


def fetch_usage(cfg):
    global _last_good
    data, err = None, None
    for source, cookie in cookie_candidates(cfg):
        try:
            data = _get_json(cookie)
            _last_good = source
            break
        except RuntimeError as e:               # bad/expired session -> try next source
            err = e
        except ConnectionError as e:
            raise RuntimeError(str(e))
    if data is None:
        raise err or RuntimeError("No GitHub session (log in to github.com in your browser "
                                  "or set cookie in config)")

    q = data.get("quotas") or {}
    pq = q.get("premiumInteractionsQuota") or {}
    if pq.get("unlimited") is True:
        return {"unlimited": True, "source": source}

    total = pq.get("total", (q.get("limits") or {}).get("premiumInteractions"))
    used = pq.get("creditsUsed", pq.get("used"))
    if used is None and total is not None:
        rem = (q.get("remaining") or {}).get("premiumInteractions")
        used = None if rem is None else total - rem
    if not total or used is None:
        raise RuntimeError("Quota fields missing")

    reset = None
    rs = q.get("resetDateUtc") or q.get("resetDate")
    if rs:
        try:
            reset = datetime.fromisoformat(rs.replace("Z", "+00:00"))
            if reset.tzinfo is None:
                reset = reset.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return {"unlimited": False, "total": float(total), "used": max(0.0, float(used)),
            "reset": reset, "source": source}


# ---------------- work-day math ----------------
def workday_progress(start, end, now, workdays):
    """Progress through a billing cycle counting only work days.

    start, end, now: naive local datetimes. Cycle covers dates [start, end).
    workdays: set of datetime.weekday() numbers (Mon=0 ... Sun=6).
    Returns (elapsed_pct or None, workdays_left_including_today, total_workdays).
    Today counts as partially elapsed (by time of day) and still 'left'.
    """
    s_day, e_day, today = start.date(), end.date(), now.date()
    total, done, left = 0, 0.0, 0
    d = s_day
    while d < e_day:
        if d.weekday() in workdays:
            total += 1
            if d < today:
                done += 1
            elif d == today:
                midnight = datetime.combine(d, datetime.min.time())
                done += (now - midnight).total_seconds() / 86400
                left += 1
            else:
                left += 1
        d += timedelta(days=1)
    if total == 0:
        return None, 0, 0
    return min(100.0, done / total * 100), left, total


def cycle_bounds(reset_utc):
    """Local naive (start, end) of the cycle that ends at reset_utc (one month long)."""
    end = reset_utc.astimezone().replace(tzinfo=None)
    m, y = end.month - 1, end.year
    if m == 0:
        m, y = 12, y - 1
    try:
        start = end.replace(year=y, month=m)
    except ValueError:                      # e.g. Mar 31 -> Feb 31
        start = end.replace(year=y, month=m, day=28)
    return start, end


def open_config():
    """Open the config in the default text editor (a browser would otherwise grab .json)."""
    load_config()                               # make sure the file exists
    try:
        app = Gio.AppInfo.get_default_for_type("text/plain", False)
        if app and app.launch([Gio.File.new_for_path(CONFIG_FILE)], None):
            return
    except Exception as e:
        print(f"open config via default editor failed: {e}", file=sys.stderr)
    subprocess.Popen(["xdg-open", CONFIG_FILE])


# ---------------- app ----------------
class App:
    def __init__(self):
        self.cfg = load_config()
        self.workdays = parse_workdays(self.cfg["workdays"])
        self.data = None
        self.error = None
        self.last_ok = None
        self.timer = None
        self.busy = False

        icon_file = os.path.join(ICON_DIR, ICON_NAME + ".png")
        has_icon = os.path.exists(icon_file)
        self.ind = AppIndicator.Indicator.new(
            APP_ID, ICON_NAME if has_icon else FALLBACK_ICON,
            AppIndicator.IndicatorCategory.APPLICATION_STATUS)
        if has_icon:
            self.ind.set_icon_theme_path(ICON_DIR)
            self.ind.set_icon_full(ICON_NAME, "Copilot")
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.ind.set_label("…", "100% ⚠")
        self.strikes = 0
        self.build_menu()
        self.refresh()
        self.schedule()
        self.start_watchdog()

    # ----- menu -----
    def build_menu(self):
        m = Gtk.Menu()
        self.mi_used = Gtk.MenuItem(label="Loading…"); self.mi_used.set_sensitive(False)
        self.mi_pace = Gtk.MenuItem(label=""); self.mi_pace.set_sensitive(False)
        self.mi_days = Gtk.MenuItem(label=""); self.mi_days.set_sensitive(False)
        self.mi_status = Gtk.MenuItem(label=""); self.mi_status.set_sensitive(False)
        for i in (self.mi_used, self.mi_pace, self.mi_days, self.mi_status):
            m.append(i)
        m.append(Gtk.SeparatorMenuItem())

        r = Gtk.MenuItem(label="Refresh now")
        r.connect("activate", lambda *_: self.refresh())
        m.append(r)

        iv = Gtk.MenuItem(label="Refresh interval")
        sub = Gtk.Menu()
        group = None
        for mins in INTERVALS:
            it = Gtk.RadioMenuItem.new_with_label_from_widget(group, f"{mins} min")
            group = group or it
            it.set_active(mins == self.cfg["interval_min"])
            it.connect("toggled", self.on_interval, mins)
            sub.append(it)
        iv.set_submenu(sub)
        m.append(iv)

        boot = Gtk.CheckMenuItem(label="Start on login")
        boot.set_active(autostart_enabled())
        boot.connect("toggled", lambda w: set_autostart(w.get_active()))
        m.append(boot)

        o = Gtk.MenuItem(label="Open GitHub usage page")
        o.connect("activate", lambda *_: webbrowser.open(SETTINGS_URL))
        m.append(o)
        c = Gtk.MenuItem(label="Open config file")
        c.connect("activate", lambda *_: open_config())
        m.append(c)

        m.append(Gtk.SeparatorMenuItem())
        q = Gtk.MenuItem(label="Quit")
        q.connect("activate", lambda *_: Gtk.main_quit())
        m.append(q)
        m.show_all()
        self.ind.set_menu(m)

    def on_interval(self, item, mins):
        if item.get_active():
            self.cfg["interval_min"] = mins
            save_config(self.cfg)
            self.schedule()

    # ----- watchdog -----
    def start_watchdog(self):
        try:
            secs = int(self.cfg.get("watchdog_sec", 0))
        except (TypeError, ValueError):
            secs = 0
        if secs > 0:
            GLib.timeout_add_seconds(max(5, secs), self._watchdog)

    def _watchdog(self):
        """Restart the process when the tray watcher is up but our item isn't registered."""
        try:
            conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            if conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "NameHasOwner", GLib.Variant("(s)", (WATCHER[0],)),
                              None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]:
                res = conn.call_sync(WATCHER[0], WATCHER[1], "org.freedesktop.DBus.Properties", "Get",
                                     GLib.Variant("(ss)", (WATCHER[0], "RegisteredStatusNotifierItems")),
                                     None, Gio.DBusCallFlags.NONE, 3000, None)
                items = res.unpack()[0]
                me = conn.get_unique_name()
                # Watchers report items as "<bus-name>@<path>" (GNOME) or "<bus-name>/<path>"
                mine = any(i == me or i.startswith((me + "@", me + "/")) for i in items)
                self.strikes = 0 if mine else self.strikes + 1
            else:
                self.strikes = 0                # no tray yet; nothing to register with
        except Exception as e:
            print(f"watchdog check failed: {e}", file=sys.stderr)
            return True
        if self.strikes >= WATCHDOG_STRIKES:
            print("watchdog: indicator not registered, restarting", file=sys.stderr)
            os.execv(sys.executable, [sys.executable] + sys.argv)
        return True

    # ----- timing -----
    def schedule(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add_seconds(self.cfg["interval_min"] * 60, self._tick)

    def _tick(self):
        self.refresh()
        return True

    def refresh(self):
        if self.busy:
            return
        self.busy = True
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            d, err = fetch_usage(self.cfg), None
        except Exception as e:
            d, err = None, str(e)
        GLib.idle_add(self._apply, d, err)

    def _apply(self, d, err):
        self.busy = False
        if d is not None:
            self.data, self.error, self.last_ok = d, None, datetime.now()
        else:
            self.error = err
        self.draw()
        return False

    # ----- render -----
    def draw(self):
        d = self.data
        if d is None:
            self.ind.set_label("⚠", "100% ⚠")
            self.mi_used.set_label(self.error or "Loading…")
            for i in (self.mi_pace, self.mi_days, self.mi_status):
                i.set_label("")
            return
        if d["unlimited"]:
            self.ind.set_label("∞", "100% ⚠")
            self.mi_used.set_label("Unlimited quota")
            return

        total, used, reset = d["total"], d["used"], d["reset"]
        pct = used / total * 100
        elapsed = None
        if reset:
            start, end = cycle_bounds(reset)
            elapsed, wd_left, wd_total = workday_progress(start, end, datetime.now(), self.workdays)

        if pct >= 100:
            dot = "🔴"
        elif elapsed is not None:
            diff = pct - elapsed
            dot = "🔴" if diff > PACE_CRIT else "🟡" if diff > PACE_WARN else "🟢"
        else:
            dot = "🔴" if pct >= CRIT_PCT else "🟡" if pct >= WARN_PCT else "🟢"
        stale = " ⚠" if self.error else ""
        self.ind.set_label(f"{dot} {pct:.0f}%{stale}", "🟢 100% ⚠")

        self.mi_used.set_label(f"Used {used:,.0f} / {total:,.0f}  ({pct:.1f}%)")

        if reset:
            if elapsed is not None:
                pace = (f"▲ {diff:.0f}% ahead of pace" if diff > PACE_WARN
                        else f"▼ {-diff:.0f}% under pace" if diff < -PACE_WARN else "● on pace")
                self.mi_pace.set_label(f"{pace} (expected {elapsed:.0f}%)")
            left = max(0.0, total - used)
            per_day = f" · ≤{left / wd_left:,.0f}/workday" if wd_left > 0 else ""
            self.mi_days.set_label(
                (f"{wd_left} workdays left" if wd_left else "No workdays left")
                + per_day + f" · resets {end:%b %d}")

        t = self.last_ok.strftime("%H:%M")
        self.mi_status.set_label(f"Stale: {self.error} (last {t})" if self.error else f"Updated {t}")


def main():
    if "--once" in sys.argv:  # CLI test: fetch once, print a summary + raw result, exit 1 on failure
        cfg = load_config()
        try:
            d = fetch_usage(cfg)
        except RuntimeError as e:
            print(f"FAILED: {e}")
            sys.exit(1)
        if d["unlimited"]:
            print(f"OK (via {d['source']}): unlimited quota")
        else:
            print(f"OK (via {d['source']}): used {d['used']:,.0f} / {d['total']:,.0f} "
                  f"({d['used'] / d['total'] * 100:.1f}%)")
        print(d)
        if not d.get("unlimited") and d.get("reset"):
            start, end = cycle_bounds(d["reset"])
            print("workday progress (elapsed%, left, total):",
                  workday_progress(start, end, datetime.now(), parse_workdays(cfg["workdays"])))
        return
    import signal
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    App()
    Gtk.main()


if __name__ == "__main__":
    main()
