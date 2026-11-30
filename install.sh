#!/usr/bin/env bash
# Copilot Usage Bar installer (Ubuntu / GNOME).
#
#   One-liner:   curl -fsSL https://raw.githubusercontent.com/amihaysarfaty/copilot-usage-bar/main/install.sh | bash
#   From clone:  ./install.sh
#   Uninstall:   ./install.sh --uninstall   (or: curl ... | bash -s -- --uninstall)
set -euo pipefail

REPO_RAW="https://raw.githubusercontent.com/amihaysarfaty/copilot-usage-bar/main"
APP_ID="copilot-usage-bar"
PY=/usr/bin/python3                     # system Python (has the apt-installed gi bindings)
BIN_DIR="$HOME/.local/bin"
ICON_DIR="$HOME/.local/share/copilot-usage"
CONFIG_FILE="$HOME/.config/copilot-usage/config.json"
AUTOSTART="$HOME/.config/autostart/$APP_ID.desktop"
SCRIPT="$BIN_DIR/$APP_ID.py"
ICON="$ICON_DIR/copilot-usage-icon.png"

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !\033[0m %s\n' "$*"; }

# Prompts read from the terminal so they also work when piped via `curl | bash`.
have_tty() { { : </dev/tty; } 2>/dev/null; }
ask() {   # ask "question" default
    local reply=""
    if have_tty; then read -r -p "$1" reply </dev/tty || true; fi
    printf '%s' "${reply:-$2}"
}

set_config() {   # set_config key json-value
    KEY="$1" VAL="$2" "$PY" - "$CONFIG_FILE" <<'EOF'
import json, os, sys
path = sys.argv[1]
os.makedirs(os.path.dirname(path), exist_ok=True)
try:
    with open(path) as f:
        cfg = json.load(f)
except (FileNotFoundError, ValueError):
    cfg = {}
cfg[os.environ["KEY"]] = json.loads(os.environ["VAL"])
os.umask(0o077)                          # file may hold a session cookie
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
os.chmod(path, 0o600)
EOF
}

stop_running() {
    local pids
    pids="$(pgrep -f "^(/usr/bin/)?python3[0-9.]* $SCRIPT( |\$)" || true)"
    if [ -n "$pids" ]; then
        # shellcheck disable=SC2086
        kill $pids 2>/dev/null || true
        sleep 1
    fi
}

uninstall() {
    stop_running
    rm -f "$SCRIPT" "$AUTOSTART"
    rm -rf "$ICON_DIR"
    ok "Uninstalled. Config (may contain your session cookie) kept at: $CONFIG_FILE"
}

install_deps() {
    local pkgs=() want_cookies=n
    if ! "$PY" - 2>/dev/null <<'EOF'
import gi
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
except ValueError:
    gi.require_version("AppIndicator3", "0.1")
EOF
    then
        pkgs+=(python3-gi gir1.2-ayatanaappindicator3-0.1)
    fi

    if ! "$PY" -c 'import browser_cookie3' 2>/dev/null; then
        if [[ "$(ask "Read your GitHub login from your browser automatically? (installs browser-cookie3) [Y/n] " y)" =~ ^[Yy] ]]; then
            want_cookies=y
            "$PY" -m pip --version >/dev/null 2>&1 || pkgs+=(python3-pip)
        fi
    fi

    if [ ${#pkgs[@]} -gt 0 ]; then
        say "Installing system packages (sudo): ${pkgs[*]}"
        sudo apt-get install -y "${pkgs[@]}" || { sudo apt-get update && sudo apt-get install -y "${pkgs[@]}"; }
    fi

    if [ "$want_cookies" = y ]; then
        say "Installing browser-cookie3"
        local pipargs=(install --user --quiet --no-warn-script-location browser-cookie3)
        "$PY" -m pip "${pipargs[@]}" >/dev/null 2>&1 \
            || "$PY" -m pip "${pipargs[@]}" --break-system-packages >/dev/null 2>&1 \
            || warn "browser-cookie3 install failed (try: $PY -m pip install --user browser-cookie3); you can paste your cookie instead."
    fi
}

get_sources() {   # sets SRC_DIR: local clone if available, else download
    local here=""
    [ -n "${BASH_SOURCE[0]:-}" ] && here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    if [ -n "$here" ] && [ -f "$here/$APP_ID.py" ]; then
        SRC_DIR="$here"
    else
        SRC_DIR="$(mktemp -d)"
        trap 'rm -rf "$SRC_DIR"' EXIT
        say "Downloading from $REPO_RAW"
        curl -fsSL "$REPO_RAW/$APP_ID.py" -o "$SRC_DIR/$APP_ID.py"
        curl -fsSL "$REPO_RAW/copilot-usage-icon.png" -o "$SRC_DIR/copilot-usage-icon.png"
    fi
}

install_files() {
    stop_running
    install -Dm755 "$SRC_DIR/$APP_ID.py" "$SCRIPT"
    install -Dm644 "$SRC_DIR/copilot-usage-icon.png" "$ICON"
    mkdir -p "$(dirname "$AUTOSTART")"
    cat > "$AUTOSTART" <<EOF
[Desktop Entry]
Type=Application
Name=Copilot Usage Bar
Exec=$PY $SCRIPT
Icon=$ICON
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=10
EOF
    ok "Installed to $SCRIPT (starts on login)"
}

first_run_setup() {
    [ -f "$CONFIG_FILE" ] && return 0
    case "$(ask "Your work week: [1] Sun-Thu  [2] Mon-Fri  (default 1): " 1)" in
        2) set_config workdays '["mon","tue","wed","thu","fri"]' ;;
        *) set_config workdays '["sun","mon","tue","wed","thu"]' ;;
    esac
}

check_login() {
    local out cookie
    say "Checking your GitHub session"
    while true; do
        if out="$("$PY" "$SCRIPT" --once 2>/dev/null)"; then
            ok "$(head -1 <<<"$out")"
            return 0
        fi
        warn "Couldn't get Copilot usage: $(head -1 <<<"$out")"
        have_tty || break
        echo "    Make sure you're logged in to github.com in your browser, or paste your session cookie:"
        echo "    github.com -> F12 -> Application/Storage -> Cookies -> https://github.com -> 'user_session'"
        cookie=""
        read -r -s -p "    user_session value (Enter to skip): " cookie </dev/tty || true
        echo
        [ -z "$cookie" ] && break
        set_config cookie "$("$PY" -c 'import json,sys; print(json.dumps(sys.argv[1].strip()))' "$cookie")"
    done
    warn "Not connected yet. Log in to github.com in your browser, or put your cookie in $CONFIG_FILE"
}

start_app() {
    if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
        warn "No graphical session detected; it will start on your next login."
        return 0
    fi
    setsid -f "$PY" "$SCRIPT" >/dev/null 2>&1
    ok "Started - look for the Copilot icon in the top bar."
}

main() {
    if [ "${1:-}" = "--uninstall" ]; then
        uninstall
        return 0
    fi
    say "Installing Copilot Usage Bar"
    install_deps
    get_sources
    install_files
    first_run_setup
    check_login
    start_app
}

main "$@"
