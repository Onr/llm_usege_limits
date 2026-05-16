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

PROVIDER_ORDER = ["claude", "gemini", "kilo", "copilot", "openai"]
PROVIDER_ALIASES = {
    "claude": "claude",
    "claude-code": "claude",
    "gemini": "gemini",
    "kilo": "kilo",
    "kilo-code": "kilo",
    "copilot": "copilot",
    "github": "copilot",
    "github-copilot": "copilot",
    "openai": "openai",
    "codex": "openai",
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

def shorten_error(text, max_len=256):
    if not text:
        return ""
    text = str(text).replace("\n", " ").strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."

def coerce_float(value, default=0.0):
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        text = text.replace(",", "")
        if text.endswith("%"):
            text = text[:-1].strip()
        try:
            return float(text)
        except ValueError:
            match = re.search(r"-?\d+(?:\.\d+)?", text)
            if match:
                try:
                    return float(match.group(0))
                except ValueError:
                    return default
        return default
    try:
        return float(value)
    except Exception:
        return default

def coerce_int(value, default=0):
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    num = coerce_float(value, None)
    return default if num is None else int(num)

def clamp_pct(value):
    pct = coerce_float(value, 0.0)
    if pct < 0:
        return 0.0
    if pct > 100:
        return 100.0
    return pct

def normalize_providers(values):
    if not values:
        return list(PROVIDER_ORDER), []
    selected = []
    unknown = []
    for value in values:
        for part in str(value).split(","):
            name = part.strip().lower()
            if not name:
                continue
            canonical = PROVIDER_ALIASES.get(name)
            if not canonical:
                unknown.append(name)
                continue
            if canonical not in selected:
                selected.append(canonical)
    if not selected and not unknown:
        selected = list(PROVIDER_ORDER)
    return selected, unknown

def extract_usage_stat(stats):
    if not stats: return 0, None
    used = stats.get("utilization")
    if used is None:
        used = stats.get("percentage")
        used = coerce_float(used, 0.0)
        if used <= 1.0:
            used *= 100
    else:
        used = coerce_float(used, 0.0)
    reset_at = stats.get("resets_at") or stats.get("reset_at")
    return used, reset_at

def get_status_color(pct):
    pct = clamp_pct(pct)
    if pct >= 90: return 'red'
    if pct >= 70: return 'yellow'
    return 'green'

def draw_progress_bar(pct, width=20):
    pct = clamp_pct(pct)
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

def get_claude_usage_via_cli():
    claude_bin = shutil.which("claude")
    if not claude_bin:
        return None, "claude CLI not found in PATH"
    try:
        proc = subprocess.run(
            [claude_bin, "-p", "--output-format", "json", "/usage"],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except Exception as e:
        return None, str(e)

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    message = None

    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            result = payload.get("result")
            if isinstance(result, str) and result.strip():
                message = result.strip()
                break

    if not message and stdout:
        message = stdout.splitlines()[-1].strip()

    if message:
        return {"message": message}, None

    details = stderr or stdout or f"exit code {proc.returncode}"
    return None, details

# --- Claude (Claude Code) ---

def get_claude_version():
    claude_bin = shutil.which("claude")
    if not claude_bin:
        return "2.1.143" # Fallback
    try:
        proc = subprocess.run([claude_bin, "--version"], capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            match = re.search(r"(\d+\.\d+\.\d+)", proc.stdout)
            if match:
                return match.group(1)
    except Exception:
        pass
    return "2.1.143"

def get_claude_usage():
    creds = load_json(os.path.expanduser("~/.claude/.credentials.json"))
    token = None
    if creds and isinstance(creds, dict):
        token = (creds.get("claudeAiOauth") or {}).get("accessToken")
    if not token:
        return {"error": "Claude auth missing", "details": "No Claude Code OAuth token found"}

    version = get_claude_version()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": f"claude-code/{version}",
        "Content-Type": "application/json",
        "anthropic-beta": "oauth-2025-04-20",
    }
    last_error = None
    
    url = "https://api.anthropic.com/api/oauth/usage"
    status, data = http_request(url, headers=headers)
    if status == 200 and isinstance(data, dict):
        return {"status": "ok", "data": data}
    last_error = f"HTTP {status}: {data}"

    cli_data, cli_error = get_claude_usage_via_cli()
    if cli_data:
        return {"status": "ok", "data": cli_data}
    if cli_error:
        if last_error:
            last_error = f"{last_error}; CLI fallback: {cli_error}"
        else:
            last_error = f"CLI fallback: {cli_error}"
    return {"error": "Claude usage unavailable", "details": last_error or "No response"}

# --- Gemini CLI ---

GEMINI_CLIENT_ID = os.getenv("GEMINI_CLIENT_ID")
GEMINI_CLIENT_SECRET = os.getenv("GEMINI_CLIENT_SECRET")

def refresh_gemini_token(refresh_token):
    """Refresh Gemini OAuth token using env-provided client credentials.

    NOTE: We intentionally do not ship client secrets in this repo. To enable
    refresh-token flow, set:
      - GEMINI_CLIENT_ID
      - GEMINI_CLIENT_SECRET
    Otherwise, callers should fall back to `gcloud auth print-access-token`.
    """
    if not GEMINI_CLIENT_ID or not GEMINI_CLIENT_SECRET:
        return None, None
    url = "https://oauth2.googleapis.com/token"
    body = {
        "client_id": GEMINI_CLIENT_ID,
        "client_secret": GEMINI_CLIENT_SECRET,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    status, data = http_request(url, method='POST', body=body)
    if status == 200 and isinstance(data, dict):
        new_token = data.get("access_token")
        expires_in = data.get("expires_in")
        if new_token and expires_in:
            # Return new token and expiry in milliseconds
            return new_token, int((time.time() + expires_in) * 1000)
    return None, None

def get_gemini_usage():
    oauth_path = os.path.expanduser("~/.gemini/oauth_creds.json")
    creds = load_json(oauth_path)

    access_token = None
    refresh_token = None
    has_oauth_creds = bool(creds and isinstance(creds, dict))
    
    if creds and isinstance(creds, dict):
        access_token = creds.get("access_token")
        refresh_token = creds.get("refresh_token")
        expiry = creds.get("expiry_date")
        
        if expiry and isinstance(expiry, (int, float)):
            # If token is expired or within 60s of expiry, try to refresh
            if (expiry / 1000) - time.time() < 60:
                if refresh_token:
                    new_token, new_expiry = refresh_gemini_token(refresh_token)
                    if new_token:
                        access_token = new_token
                        # We don't save back to disk to avoid permission issues, 
                        # just use it for this session.
                    else:
                        access_token = None
                else:
                    access_token = None

    # Fall back to gcloud if Gemini OAuth token is missing or expired/refresh failed.
    is_gcloud_token = False
    if not access_token:
        access_token = get_cli_access_token_from_gcloud()
        is_gcloud_token = True

    if not access_token:
        return {
            "error": "Gemini auth missing",
            "details": "Gemini OAuth token is missing/expired and gcloud fallback failed. Re-auth with `gemini` and rerun.",
        }

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "User-Agent": "GeminiCLI/1.0",
        "X-Goog-Api-Client": "cloud-code-gemini-cli/1.0",
    }

    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT_ID")
    
    # If using gcloud token, we MUST have a project ID to use as quota project
    if not project_id and is_gcloud_token:
        try:
            proc = subprocess.run(["gcloud", "config", "get-value", "project"], capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                project_id = proc.stdout.strip()
        except:
            pass

    if project_id:
        headers["X-Goog-User-Project"] = project_id

    load_body = {
        "metadata": {
            "ideType": "IDE_UNSPECIFIED",
            "platform": "PLATFORM_UNSPECIFIED",
            "pluginType": "GEMINI",
        }
    }
    # Only send project_id if it's explicitly set or found
    if project_id:
        load_body["cloudaicompanionProject"] = project_id

    status, load_resp = http_request(
        "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
        method='POST',
        headers=headers,
        body=load_body
    )

    if status != 200 or not isinstance(load_resp, dict):
        details = f"HTTP {status}: {load_resp}"
        if status == 403 and "Application Default Credentials" in str(load_resp):
            if is_gcloud_token:
                details = "API rejected gcloud token as Application Default Credentials (ADC). Set GOOGLE_CLOUD_PROJECT or run `gemini` to refresh session."
            else:
                details = "API rejected token as Application Default Credentials (ADC). Run `gemini` once to refresh your session."
        return {"error": "Gemini usage fetch failed", "details": details}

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
    account_id = None
    if auth and isinstance(auth, dict):
        tokens = auth.get("tokens") or {}
        token = tokens.get("access_token")
        account_id = tokens.get("account_id")
    if not token:
        return {"error": "OpenAI auth missing", "hint": "No Codex access token found"}

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "codex-cli",
        "Origin": "https://chatgpt.com",
        "Referer": "https://chatgpt.com/",
    }
    if account_id:
        headers["ChatGPT-Account-Id"] = str(account_id)
    urls = [
        "https://chatgpt.com/backend-api/wham/usage",
        "https://chat.openai.com/backend-api/wham/usage",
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
    kilo_bin = shutil.which("kilo")
    
    # Fallback search if not in PATH
    if not kilo_bin:
        search_paths = [
            os.path.expanduser("~/.local/bin/kilo"),
            os.path.expanduser("~/.nvm/versions/node/*/bin/kilo"),
            "/usr/local/bin/kilo",
        ]
        import glob
        for p in search_paths:
            matches = glob.glob(p)
            if matches:
                kilo_bin = matches[0]
                break

    if not kilo_bin:
        return {"error": "Kilo CLI not found", "details": "Install with `npm install -g @kilocode/cli`"}

    try:
        proc = subprocess.run([kilo_bin, "stats", "--days", "1"], capture_output=True, text=True, timeout=20)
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

def _parse_copilot_usage(output):
    plain = output or ""
    plain = re.sub(r"\x1b\][^\x07]*(?:\x07|\x1b\\)", "", plain)      # OSC
    plain = re.sub(r"\x1bP.*?\x1b\\", "", plain, flags=re.S)         # DCS
    plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", plain)          # CSI
    plain = plain.replace("\r", "\n")

    m = re.findall(r"Requests\s*:?\s*(\d+)\s+Premium(?:\s*\(([^)]+)\))?", plain, flags=re.I)
    if m:
        usage, elapsed = m[-1][0], (m[-1][1] or "")
        return {
            "status": "ok",
            "usage": usage,
            "limit": "300 (est.)",
            "elapsed": elapsed,
        }, plain

    m = re.findall(r"Requests\s*:?\s*(\d+)", plain, flags=re.I)
    if m:
        return {
            "status": "ok",
            "usage": m[-1],
            "limit": "300 (est.)",
            "elapsed": "",
        }, plain

    m = re.findall(r"Remaining\s+reqs\.\s*:?\s*([0-9]+(?:\.[0-9]+)?)%", plain, flags=re.I)
    if m:
        remaining_pct = clamp_pct(m[-1])
        used_pct = clamp_pct(100.0 - remaining_pct)
        limit = 300
        used_estimate = int(round((used_pct / 100.0) * limit))
        return {
            "status": "ok",
            "usage": used_estimate,
            "limit": f"{limit} (est.)",
            "elapsed": "",
            "remaining_pct": remaining_pct,
            "used_pct": used_pct,
        }, plain

    return None, plain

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

            now = time.time()
            has_usage_summary = (b"Requests" in buf and b"Premium" in buf) or (b"Remaining reqs." in buf)
            if (not sent_exit) and has_usage_summary:
                sent_exit = send("/exit")
            elif (not sent_exit) and (now - start) > 12:
                # Newer Copilot builds already show "Remaining reqs." on startup.
                # If it doesn't show up quickly, try the slash command once.
                send("/usage")
                send("")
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
        output, err = _run_copilot_slash_usage(timeout_s=30)
        plain = ""
        result = None
        if output:
            result, plain = _parse_copilot_usage(output)

        if not result:
            if err:
                result = {"error": "Copilot usage unavailable", "details": err}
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

def collect_usage(selected=None):
    selected = selected or PROVIDER_ORDER
    snapshot = {}
    if "claude" in selected:
        snapshot["claude"] = get_claude_usage()
    if "gemini" in selected:
        snapshot["gemini"] = get_gemini_usage()
    if "kilo" in selected:
        snapshot["kilo"] = get_kilo_usage()
    if "copilot" in selected:
        snapshot["copilot"] = get_copilot_usage()
    if "openai" in selected:
        snapshot["openai"] = get_openai_usage()
    return snapshot

def render_usage_lines(snapshot, checked_at, live=False, interval=30, selected=None):
    selected = set(selected or PROVIDER_ORDER)
    lines = []
    title = "LLM Usage Monitor (Live)" if live else "LLM Usage Monitor"
    lines.append(colorize(title, "bold"))
    lines.append(f"Checked at: {checked_at}")
    if live:
        lines.append(colorize(f"Auto-refresh: {interval}s  |  Ctrl+C to exit", "blue"))

    # Claude
    if "claude" in selected:
        lines.append("")
        lines.append(colorize("--- Claude Code ---", "blue"))
        claude = snapshot.get("claude", {})
        if claude.get("status") == "ok":
            data = claude["data"]
            rendered = False
            for window, label in [("five_hour", "5-Hour"), ("seven_day", "7-Day")]:
                if stats := data.get(window):
                    used, reset_at = extract_usage_stat(stats)
                    reset = format_reset_time(reset_at)
                    lines.append(f"  {label:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
                    rendered = True
            if not rendered:
                message = data.get("message")
                if message:
                    lines.append(f"  {message}")
                else:
                    lines.append("  Usage details are not currently available from Claude endpoints.")
        else:
            err = claude.get("error")
            details = shorten_error(claude.get("details", ""))
            lines.append(f"  {colorize(err, 'red')} ({details})")

    # Gemini
    if "gemini" in selected:
        lines.append("")
        lines.append(colorize("--- Gemini CLI ---", "blue"))
        gemini = snapshot.get("gemini", {})
        if gemini.get("status") == "ok":
            lines.append(f"  Tier: {colorize(gemini.get('tier', 'Unknown'), 'bold')}")
            buckets = gemini.get("buckets", [])
            # Sort and limit to top 6 models to keep it clean
            buckets.sort(key=lambda b: coerce_float(b.get("remainingFraction", 1), 1.0))
            for bucket in buckets[:6]:
                model = bucket.get("modelId", "unknown").split("/")[-1]
                rem = coerce_float(bucket.get("remainingFraction", 0), 0.0)
                rem = min(max(rem, 0.0), 1.0)
                used = clamp_pct((1 - rem) * 100)
                reset = format_reset_time(bucket.get("resetTime"))
                lines.append(f"  {model:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
        else:
            err = gemini.get("error")
            details = shorten_error(gemini.get("details", ""))
            lines.append(f"  {colorize(err, 'red')} ({details})")

    # Kilo
    if "kilo" in selected:
        lines.append("")
        lines.append(colorize("--- Kilo Code ---", "blue"))
        kilo = snapshot.get("kilo", {})
        if kilo.get("status") == "ok":
            lines.append(f"  Last 24h: {colorize(kilo['messages'], 'bold')} messages, Cost: ${colorize(kilo['cost'], 'bold')}")
        else:
            lines.append(f"  {colorize(kilo['error'], 'red')} ({kilo.get('details', '')})")

    # Copilot
    if "copilot" in selected:
        lines.append("")
        lines.append(colorize("--- GitHub Copilot ---", "blue"))
        copilot = snapshot.get("copilot", {})
        if copilot.get("status") == "ok":
            used = coerce_int(copilot.get("usage", 0), 0)
            limit = 300 # Assuming Pro limit
            pct = (used / limit) * 100 if limit > 0 else 0
            lines.append(f"  Session  [{draw_progress_bar(pct)}] {used}/{limit} Premium Requests (Est.)")
        else:
            lines.append(f"  {colorize(copilot['error'], 'red')} ({copilot.get('details', '')})")

    # OpenAI
    if "openai" in selected:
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
                    used = clamp_pct(coerce_float(stats.get("used_percent", 0), 0.0))
                    reset_secs = stats.get('reset_after_seconds', 0)
                    reset = format_delta(timedelta(seconds=reset_secs))
                    used_disp = int(round(used))
                    lines.append(f"  {label:<8} [{draw_progress_bar(used)}] {used_disp:>5}% (Resets in {reset})")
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
    if out:
        return out
    message = data.get("message")
    if message:
        return [shorten_error(message, 48)]
    return ["No usage data"]

def gemini_card(snapshot):
    gemini = snapshot.get("gemini", {})
    if gemini.get("status") != "ok":
        return [colorize("Error", "red"), shorten_error(gemini.get("details", ""), 48)]
    out = [f"Tier: {gemini.get('tier', 'Unknown')}"]
    buckets = gemini.get("buckets", [])
    rows = []
    for bucket in buckets:
        model = bucket.get("modelId", "unknown").split("/")[-1].replace("_vertex", "")
        rem = coerce_float(bucket.get("remainingFraction", 0), 0.0)
        rem = min(max(rem, 0.0), 1.0)
        used = clamp_pct((1 - rem) * 100)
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
    used = coerce_int(copilot.get("usage", 0), 0)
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
        used = clamp_pct(coerce_float(stats.get("used_percent", 0), 0.0))
        secs = stats.get("reset_after_seconds", 0)
        reset = format_delta(timedelta(seconds=secs))
        used_disp = int(round(used))
        out.append(f"{label:<9}[{draw_progress_bar(used, width=12)}] {used_disp:>4}%")
        out.append(f"Reset: {reset}")
    return out

def render_live_columns(snapshot, checked_at, interval, selected=None):
    selected = set(selected or PROVIDER_ORDER)
    header = [
        colorize("LLM Usage Monitor (Live)", "bold"),
        f"Checked at: {checked_at}",
        colorize(f"Auto-refresh: {interval}s  |  Ctrl+C to exit", "blue"),
        "",
    ]
    providers = []
    if "claude" in selected:
        providers.append(("Claude Code", claude_card(snapshot)))
    if "gemini" in selected:
        providers.append(("Gemini CLI", gemini_card(snapshot)))
    if "kilo" in selected:
        providers.append(("Kilo Code", kilo_card(snapshot)))
    if "copilot" in selected:
        providers.append(("GitHub Copilot", copilot_card(snapshot)))
    if "openai" in selected:
        providers.append(("OpenAI Codex", openai_card(snapshot)))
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

def display_usage(selected=None):
    checked_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    snapshot = collect_usage(selected)
    print("\n".join(render_usage_lines(snapshot, checked_at, selected=selected)))
    print("")

def display_live(interval=30, selected=None):
    try:
        print("\033[?25l", end="", flush=True)  # Hide cursor
        while True:
            checked_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            snapshot = collect_usage(selected)
            lines = render_live_columns(snapshot, checked_at, int(interval), selected=selected)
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
    parser.add_argument("--provider", action="append", default=[], help="Limit output to provider(s). Repeatable or comma-separated.")
    parser.add_argument("--json", action="store_true", help="Output usage data as JSON")
    parser.add_argument("providers", nargs="*", help="Provider filter (e.g. openai, claude).")
    args = parser.parse_args()
    selected, unknown = normalize_providers(args.provider + args.providers)
    if unknown:
        unknown_list = ", ".join(sorted(set(unknown)))
        valid_list = ", ".join(PROVIDER_ORDER)
        print(f"Unknown provider(s): {unknown_list}")
        print(f"Valid providers: {valid_list}")
        sys.exit(2)

    try:
        if args.json:
            snapshot = collect_usage(selected)
            print(json.dumps(snapshot, indent=2))
        elif args.live:
            display_live(max(2, args.interval), selected=selected)
        else:
            display_usage(selected=selected)
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(1)
