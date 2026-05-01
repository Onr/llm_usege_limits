#!/usr/bin/env python3
import argparse
import os
import sys
import json
import subprocess
import time
import re
import shutil
import urllib.request
import urllib.parse
import signal
import pty
import select
import fcntl
import termios
import struct
from datetime import datetime, timedelta
from pathlib import Path

# --- Configuration & Constants ---

COLORS = {
    'green': '\033[32m',
    'yellow': '\033[33m',
    'red': '\033[31m',
    'blue': '\033[34m',
    'bold': '\033[1m',
    'reset': '\033[0m'
}

GEMINI_TIERS = {
    "3-Flash": ["gemini-3-flash-preview"],
    "Flash": ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"],
    "Pro": ["gemini-2.5-pro", "gemini-3-pro-preview"],
}

# --- Utility Functions ---

def format_delta(delta):
    if delta.total_seconds() < 0: return "Now"
    
    total_seconds = int(delta.total_seconds())
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    
    return " ".join(parts)

def colorize(text, color):
    return f"{COLORS[color]}{text}{COLORS['reset']}"

def shorten_error(text, max_len=140):
    if not text:
        return ""
    text = str(text).replace("\n", " ").strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."

def extract_usage_stat(stats):
    if not stats: return 0, None
    used = stats.get("utilization")
    if used is None:
        used = stats.get("percentage")
        if used is not None and isinstance(used, (int, float)) and used <= 1.0:
            used *= 100
    used = used or 0
    reset_at = stats.get("resets_at") or stats.get("reset_at")
    return used, reset_at

def get_status_color(pct):
    if pct >= 90: return 'red'
    if pct >= 70: return 'yellow'
    return 'green'

def draw_progress_bar(pct, width=20):
    filled = int(width * pct / 100)
    bar = "█" * filled + "░" * (width - filled)
    color = get_status_color(pct)
    return colorize(bar, color)

def format_reset_time(iso_time):
    if not iso_time: return "N/A"
    try:
        dt = datetime.fromisoformat(iso_time.replace('Z', '+00:00'))
        now = datetime.now(dt.tzinfo)
        delta = dt - now
        return format_delta(delta)
    except:
        return iso_time[:16].replace('T', ' ')

def http_request(url, method='GET', headers=None, body=None):
    headers = headers or {}
    data = json.dumps(body).encode('utf-8') if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            content = resp.read().decode('utf-8')
            try:
                return resp.status, json.loads(content)
            except:
                return resp.status, content
    except urllib.error.HTTPError as e:
        try:
            content = e.read().decode('utf-8')
            try:
                return e.code, json.loads(content)
            except:
                return e.code, content
        except:
            return e.code, str(e)
    except Exception as e:
        return 0, f"{type(e).__name__}: {str(e)}"

# --- Local Helpers ---

def load_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None

def get_cli_access_token_from_gcloud():
    try:
        proc = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            token = proc.stdout.strip()
            return token if token else None
    except Exception:
        pass
    return None

# --- Claude (Claude Code) ---

def get_claude_usage():
    creds = load_json(os.path.expanduser("~/.claude/.credentials.json"))
    token = None
    if creds and isinstance(creds, dict):
        token = (creds.get("claudeAiOauth") or {}).get("accessToken")
    if not token:
        return {"error": "Claude auth missing", "details": "No Claude Code OAuth token found"}

    # Try API endpoints first.
    urls = [
        "https://api.anthropic.com/api/oauth/usage",
        "https://api.anthropic.com/v1/oauth/usage",
        "https://api.anthropic.com/api/v1/oauth/usage",
        "https://claude.ai/api/usage",
    ]
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "claude-code",
        "Content-Type": "application/json",
        "anthropic-beta": "oauth-2025-04-20,claude-code-20250219",
        "anthropic-version": "2023-06-01",
    }
    last_error = None
    for url in urls:
        status, data = http_request(url, headers=headers)
        if status == 200 and isinstance(data, dict):
            # Normalize flat response if needed
            if "session" in data and "five_hour" not in data:
                data = {
                    "five_hour": {
                        "utilization": data.get("session"),
                        "resets_at": data.get("session_reset_at")
                    },
                    "seven_day": {
                        "utilization": data.get("seven_day"),
                        "resets_at": data.get("seven_day_reset_at")
                    }
                }
            return {"status": "ok", "data": data}
        last_error = f"HTTP {status}: {data}"
    return {"error": "Claude usage unavailable", "details": last_error or "No response"}

# --- Gemini CLI ---

def get_gemini_usage():
    oauth_path = os.path.expanduser("~/.gemini/oauth_creds.json")
    creds = load_json(oauth_path)

    access_token = None
    has_oauth_creds = bool(creds and isinstance(creds, dict))
    if creds and isinstance(creds, dict):
        access_token = creds.get("access_token")
        expiry = creds.get("expiry_date")
        if expiry and isinstance(expiry, (int, float)):
            # Refresh via gcloud if token is expired or within 60s of expiry
            if (expiry / 1000) - time.time() < 60:
                access_token = None

    # Fall back to gcloud if Gemini OAuth token is missing or expired.
    if not access_token:
        access_token = get_cli_access_token_from_gcloud()

    if not access_token:
        return {
            "error": "Gemini auth missing",
            "details": "Gemini OAuth token is missing/expired. Re-auth with `gemini` and rerun.",
        }

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT_ID")

    load_body = {
        "metadata": {
            "ideType": "IDE_UNSPECIFIED",
            "platform": "PLATFORM_UNSPECIFIED",
            "pluginType": "GEMINI",
        }
    }
    if project_id:
        load_body["cloudaicompanionProject"] = project_id
        load_body["metadata"]["duetProject"] = project_id

    status, load_resp = http_request(
        "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
        method='POST',
        headers=headers,
        body=load_body
    )

    if status != 200 or not isinstance(load_resp, dict):
        return {"error": "Gemini usage fetch failed", "details": f"HTTP {status}: {load_resp}"}

    if not project_id:
        project_id = load_resp.get("cloudaicompanionProject")

    tier = None
    if isinstance(load_resp.get("paidTier"), dict):
        tier = load_resp.get("paidTier", {}).get("name")
    if not tier and isinstance(load_resp.get("currentTier"), dict):
        tier = load_resp.get("currentTier", {}).get("name")

    if not project_id:
        return {"error": "Gemini project missing", "details": "No Code Assist project found (set GOOGLE_CLOUD_PROJECT)"}

    status, quota = http_request(
        "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuota",
        method='POST',
        headers=headers,
        body={"project": project_id}
    )

    if status != 200 or not isinstance(quota, dict):
        return {"error": "Gemini quota fetch failed", "details": f"HTTP {status}: {quota}"}

    return {
        "status": "ok",
        "tier": tier or "Unknown",
        "buckets": quota.get("buckets", [])
    }

# --- OpenAI (Codex) ---

def get_openai_usage():
    auth = load_json(os.path.expanduser("~/.codex/auth.json"))
    token = None
    if auth and isinstance(auth, dict):
        token = (auth.get("tokens") or {}).get("access_token")
    if not token:
        return {"error": "OpenAI auth missing", "hint": "No Codex access token found"}

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "codex-cli",
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/",
    }
    urls = [
        "https://chatgpt.com/backend-api/codex/usage",
        "https://chatgpt.com/api/codex/usage",
    ]
    last_error = None
    for url in urls:
        status, data = http_request(url, headers=headers)
        if status == 200 and isinstance(data, dict):
            return {"status": "ok", "data": data}
        last_error = f"HTTP {status}: {data}"

    return {"error": "OpenAI usage unavailable", "hint": last_error or "No response"}

# --- Kilo (Kilo Code) ---

def get_kilo_usage():
    try:
        proc = subprocess.run(["kilo", "stats", "--days", "1"], capture_output=True, text=True, timeout=20)
        if proc.returncode == 0:
            # Parse output for cost or messages
            output = proc.stdout
            import re
            messages = re.search(r"Messages\s+(\d+)", output)
            cost = re.search(r"Total Cost\s+\$(\d+\.\d+)", output)
            return {
                "status": "ok",
                "messages": messages.group(1) if messages else "0",
                "cost": cost.group(1) if cost else "0.00"
            }
        return {"error": "Kilo stats failed", "details": proc.stderr}
    except Exception as e:
        return {"error": "Failed to fetch Kilo usage", "details": str(e)}

# --- Copilot (GitHub) ---

_COPILOT_USAGE_CACHE = {"at": 0.0, "value": None}


def _run_copilot_slash_usage(timeout_s=25):
    copilot_bin = shutil.which("copilot")
    if not copilot_bin:
        return None, "copilot CLI not found in PATH"

    # /usage is a CLI slash command (not an LLM prompt). It only works in interactive mode.
    # Use a PTY with a controlling terminal so Copilot's TUI actually renders.
    argv = [
        copilot_bin,
        "--no-color",
        "--no-mouse",
        "--no-custom-instructions",
        "--disable-builtin-mcps",
        "--log-level",
        "error",
    ]

    try:
        import fcntl, termios, struct, signal  # local import: optional deps for PTY sizing/termination
    except Exception:
        fcntl = termios = struct = signal = None

    pid, master_fd = pty.fork()
    if pid == 0:
        try:
            env = os.environ.copy()
            env.setdefault("TERM", "xterm-256color")
            # PTYs default to a 0x0 window size; Copilot's TUI won't render without a real size.
            env.setdefault("COLUMNS", "140")
            env.setdefault("LINES", "40")
            os.execve(copilot_bin, argv, env)
        except Exception:
            os._exit(1)

    if fcntl and termios and struct:
        try:
            fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))
        except Exception:
            pass

    buf = bytearray()
    sent_usage = False
    sent_exit = False
    start = time.time()

    def send(line: str):
        try:
            os.write(master_fd, (line + "\n").encode("utf-8"))
            return True
        except OSError:
            return False

    def child_exited():
        try:
            wpid, _ = os.waitpid(pid, os.WNOHANG)
            return wpid == pid
        except ChildProcessError:
            return True

    try:
        while True:
            if time.time() - start > timeout_s:
                break

            r, _, _ = select.select([master_fd], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master_fd, 8192)
                except OSError:
                    break
                if chunk:
                    buf.extend(chunk)

            # Copilot may take a few seconds to load its environment; wait a bit before sending.
            ready = (b"Environment loaded" in buf) or ((time.time() - start) > 8)
            if not sent_usage and ready:
                sent_usage = send("/usage")

            if sent_usage and (not sent_exit) and (b"Requests" in buf and b"Premium" in buf):
                sent_exit = send("/exit")

            if child_exited():
                break

        if not sent_exit:
            send("/exit")

        # Give it a moment to exit cleanly and flush output.
        flush_deadline = time.time() + 5
        while time.time() < flush_deadline and not child_exited():
            r, _, _ = select.select([master_fd], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master_fd, 8192)
                except OSError:
                    break
                if chunk:
                    buf.extend(chunk)

        if not child_exited() and signal:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except Exception:
                pass

        return buf.decode("utf-8", errors="ignore"), None
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass


def get_copilot_usage():
    # Cache to avoid spawning copilot every refresh in --live mode.
    now = time.time()
    cached = _COPILOT_USAGE_CACHE.get("value")
    if cached and (now - _COPILOT_USAGE_CACHE.get("at", 0)) < 120:
        return cached

    try:
        output, err = _run_copilot_slash_usage(timeout_s=25)
        if err:
            result = {"error": "Copilot usage unavailable", "details": err}
        else:
            # Extract: "Requests  <N> Premium (14s)"
            plain = output or ""
            # Strip common terminal control sequences (CSI/OSC/DCS) so regex sees the text.
            plain = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", plain)  # OSC
            plain = re.sub(r"\x1bP.*?\x1b\\", "", plain, flags=re.S)        # DCS
            plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", plain)          # CSI
            plain = plain.replace("\r", "\n")
            m = re.findall(r"Requests\s*:?\s*(\d+)\s+Premium(?:\s*\(([^)]+)\))?", plain)
            if m:
                usage, elapsed = m[-1][0], (m[-1][1] or "")
                result = {
                    "status": "ok",
                    "usage": usage,
                    "limit": "300 (est.)",
                    "elapsed": elapsed,
                }
            else:
                result = {"error": "Copilot usage parse failed", "details": shorten_error(plain, 200)}

        _COPILOT_USAGE_CACHE["at"] = now
        _COPILOT_USAGE_CACHE["value"] = result
        return result
    except Exception as e:
        return {"error": "Failed to fetch Copilot usage", "details": str(e)}

# --- Main Interface ---

def print_header(title):
    print(f"\n{colorize(f'--- {title} ---', 'blue')}")

def collect_usage():
    return {
        "claude": get_claude_usage(),
        "gemini": get_gemini_usage(),
        "kilo": get_kilo_usage(),
        "copilot": get_copilot_usage(),
        "openai": get_openai_usage(),
    }

def render_usage_lines(snapshot, checked_at, live=False, interval=30):
    lines = []
    title = "LLM Usage Monitor (Live)" if live else "LLM Usage Monitor"
    lines.append(colorize(title, "bold"))
    lines.append(f"Checked at: {checked_at}")
    if live:
        lines.append(colorize(f"Auto-refresh: {interval}s  |  Ctrl+C to exit", "blue"))

    # Claude
    lines.append("")
    lines.append(colorize("--- Claude Code ---", "blue"))
    claude = snapshot.get("claude", {})
    if claude.get("status") == "ok":
        data = claude["data"]
        for window, label in [("five_hour", "5-Hour"), ("seven_day", "7-Day")]:
            if stats := data.get(window):
                used, reset_at = extract_usage_stat(stats)
                reset = format_reset_time(reset_at)
                lines.append(f"  {label:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
    else:
        err = claude.get("error")
        details = shorten_error(claude.get("details", ""))
        lines.append(f"  {colorize(err, 'red')} ({details})")

    # Gemini
    lines.append("")
    lines.append(colorize("--- Gemini CLI ---", "blue"))
    gemini = snapshot.get("gemini", {})
    if gemini.get("status") == "ok":
        lines.append(f"  Tier: {colorize(gemini.get('tier', 'Unknown'), 'bold')}")
        buckets = gemini.get("buckets", [])
        # Sort and limit to top 6 models to keep it clean
        buckets.sort(key=lambda b: b.get("remainingFraction", 1))
        for bucket in buckets[:6]:
            model = bucket.get("modelId", "unknown").split("/")[-1]
            rem = bucket.get("remainingFraction", 0)
            used = (1 - rem) * 100
            reset = format_reset_time(bucket.get("resetTime"))
            lines.append(f"  {model:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
    else:
        err = gemini.get("error")
        details = shorten_error(gemini.get("details", ""))
        lines.append(f"  {colorize(err, 'red')} ({details})")

    # Kilo
    lines.append("")
    lines.append(colorize("--- Kilo Code ---", "blue"))
    kilo = snapshot.get("kilo", {})
    if kilo.get("status") == "ok":
        lines.append(f"  Last 24h: {colorize(kilo['messages'], 'bold')} messages, Cost: ${colorize(kilo['cost'], 'bold')}")
    else:
        lines.append(f"  {colorize(kilo['error'], 'red')} ({kilo.get('details', '')})")

    # Copilot
    lines.append("")
    lines.append(colorize("--- GitHub Copilot ---", "blue"))
    copilot = snapshot.get("copilot", {})
    if copilot.get("status") == "ok":
        used = int(copilot['usage'])
        limit = 300 # Assuming Pro limit
        pct = (used / limit) * 100 if limit > 0 else 0
        lines.append(f"  Session  [{draw_progress_bar(pct)}] {used}/{limit} Premium Requests (Est.)")
    else:
        lines.append(f"  {colorize(copilot['error'], 'red')} ({copilot.get('details', '')})")

    # OpenAI
    lines.append("")
    lines.append(colorize("--- OpenAI Codex ---", "blue"))
    openai = snapshot.get("openai", {})
    if openai.get("status") == "ok":
        data = openai["data"]
        plan = data.get("plan_type", "Unknown")
        lines.append(f"  Plan: {colorize(plan, 'bold')}")
        rl = data.get("rate_limit", {})
        for window, label in [("primary_window", "Primary"), ("secondary_window", "Secondary")]:
            if stats := rl.get(window):
                used = stats.get('used_percent', 0)
                reset_secs = stats.get('reset_after_seconds', 0)
                reset = format_delta(timedelta(seconds=reset_secs))
                lines.append(f"  {label:<8} [{draw_progress_bar(used)}] {used:>5}% (Resets in {reset})")
    else:
        lines.append(f"  {colorize(openai['error'], 'red')} ({shorten_error(openai.get('hint', ''))})")

    lines.append("")
    lines.append("=" * 50)
    return lines

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

def strip_ansi(text):
    return ANSI_RE.sub("", text or "")

def visible_len(text):
    return len(strip_ansi(text))

def pad_visible(text, width):
    text = text or ""
    plain = strip_ansi(text)
    if len(plain) > width:
        plain = plain[: max(0, width - 3)] + "..."
        return plain
    return text + (" " * (width - len(plain)))

def render_card(title, body_lines, width):
    inner = width - 2
    top = "┌" + ("─" * inner) + "┐"
    bottom = "└" + ("─" * inner) + "┘"
    title_line = "│" + pad_visible(colorize(title, "bold"), inner) + "│"
    content = ["│" + pad_visible(line, inner) + "│" for line in body_lines]
    return [top, title_line] + content + [bottom]

def claude_card(snapshot):
    claude = snapshot.get("claude", {})
    if claude.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(claude.get("details", ""), 48)]
    data = claude.get("data", {})
    out = []
    for window, label in [("five_hour", "5h"), ("seven_day", "7d")]:
        stats = data.get(window)
        if not stats:
            continue
        used, reset_at = extract_usage_stat(stats)
        reset = format_reset_time(reset_at)
        out.append(f"{label:<2} [{draw_progress_bar(used, width=12)}] {used:>5.1f}%")
        out.append(f"Reset: {reset}")
    return out or ["No usage data"]

def gemini_card(snapshot):
    gemini = snapshot.get("gemini", {})
    if gemini.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(gemini.get("details", ""), 48)]
    out = [f"Tier: {gemini.get('tier', 'Unknown')}"]
    buckets = gemini.get("buckets", [])
    rows = []
    for bucket in buckets:
        model = bucket.get("modelId", "unknown").split("/")[-1].replace("_vertex", "")
        rem = bucket.get("remainingFraction", 0)
        used = (1 - rem) * 100
        rows.append((used, model, bucket.get("resetTime")))
    rows.sort(key=lambda x: x[0], reverse=True)
    for used, model, reset_time in rows[:6]:
        out.append(f"{model[:18]:<18} {used:>5.1f}%")
        out.append(f"Reset: {format_reset_time(reset_time)}")
    return out

def kilo_card(snapshot):
    kilo = snapshot.get("kilo", {})
    if kilo.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(kilo.get("details", ""), 48)]
    return [
        f"Messages (24h): {kilo.get('messages', '0')}",
        f"Cost (24h):    ${kilo.get('cost', '0.00')}",
    ]

def copilot_card(snapshot):
    copilot = snapshot.get("copilot", {})
    if copilot.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(copilot.get("details", ""), 48)]
    used = int(copilot.get("usage", 0))
    limit = 300
    pct = (used / limit) * 100 if limit > 0 else 0
    return [
        f"Premium [{draw_progress_bar(pct, width=12)}]",
        f"Used: {used}/{limit}",
    ]

def openai_card(snapshot):
    openai = snapshot.get("openai", {})
    if openai.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(openai.get("hint", ""), 48)]
    data = openai.get("data", {})
    rl = data.get("rate_limit", {})
    out = [f"Plan: {data.get('plan_type', 'Unknown')}"]
    for window, label in [("primary_window", "Primary"), ("secondary_window", "Secondary")]:
        stats = rl.get(window)
        if not stats:
            continue
        used = stats.get("used_percent", 0)
        secs = stats.get("reset_after_seconds", 0)
        reset = format_delta(timedelta(seconds=secs))
        out.append(f"{label:<9}[{draw_progress_bar(used, width=12)}] {used:>4}%")
        out.append(f"Reset: {reset}")
    return out

def render_live_columns(snapshot, checked_at, interval):
    header = [
        colorize("LLM Usage Monitor (Live)", "bold"),
        f"Checked at: {checked_at}",
        colorize(f"Auto-refresh: {interval}s  |  Ctrl+C to exit", "blue"),
        "",
    ]
    providers = [
        ("Claude Code", claude_card(snapshot)),
        ("Gemini CLI", gemini_card(snapshot)),
        ("Kilo Code", kilo_card(snapshot)),
        ("GitHub Copilot", copilot_card(snapshot)),
        ("OpenAI Codex", openai_card(snapshot)),
    ]
    term_width = shutil.get_terminal_size((140, 40)).columns
    min_card = 34
    cols = max(1, term_width // (min_card + 2))
    card_w = max(min_card, (term_width - (cols - 1)) // cols)
    cards = [render_card(title, body, card_w) for title, body in providers]

    lines = list(header)
    for i in range(0, len(cards), cols):
        row_cards = cards[i:i + cols]
        row_height = max(len(c) for c in row_cards)
        padded = []
        for card in row_cards:
            pad_line = "│" + (" " * (card_w - 2)) + "│"
            padded.append(card + [pad_line] * (row_height - len(card)))
        for r in range(row_height):
            lines.append(" ".join(card[r] for card in padded))
        lines.append("")
    return lines

def display_usage():
    checked_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    snapshot = collect_usage()
    print("\n".join(render_usage_lines(snapshot, checked_at)))
    print("")

def display_live(interval=30):
    try:
        print("\033[?25l", end="", flush=True)  # Hide cursor
        while True:
            checked_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            snapshot = collect_usage()
            lines = render_live_columns(snapshot, checked_at, int(interval))
            print("\033[2J\033[H", end="")  # Clear screen + home
            print("\n".join(lines), flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        print("\033[?25h", end="", flush=True)  # Show cursor

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="LLM usage monitor")
    parser.add_argument("--live", action="store_true", help="Enable live updating terminal dashboard")
    parser.add_argument("--interval", type=float, default=30, help="Refresh interval in seconds for --live mode")
    args = parser.parse_args()

    try:
        if args.live:
            display_live(max(2, args.interval))
        else:
            display_usage()
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(1)
