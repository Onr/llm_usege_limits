#!/usr/bin/env python3
import os
import sys
import json
import subprocess
import time
import urllib.request
import urllib.parse
from datetime import datetime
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

def colorize(text, color):
    return f"{COLORS[color]}{text}{COLORS['reset']}"

def shorten_error(text, max_len=140):
    if not text:
        return ""
    text = str(text).replace("\n", " ").strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."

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
        if delta.total_seconds() < 0: return "Now"
        
        hours, remainder = divmod(int(delta.total_seconds()), 3600)
        minutes = remainder // 60
        if hours > 0: return f"{hours}h {minutes}m"
        return f"{minutes}m"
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

    # Prefer Claude Code OAuth usage endpoint.
    urls = [
        "https://api.anthropic.com/api/oauth/usage",
        "https://claude.ai/api/usage",
    ]
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "claude-code",
    }
    last_error = None
    for url in urls:
        status, data = http_request(url, headers=headers)
        if status == 200 and isinstance(data, dict):
            return {"status": "ok", "data": data}
        last_error = f"HTTP {status}: {data}"
    return {"error": "Claude usage unavailable", "details": last_error or "No response"}

# --- Gemini CLI ---

def get_gemini_usage():
    oauth_path = os.path.expanduser("~/.gemini/oauth_creds.json")
    creds = load_json(oauth_path)

    access_token = None
    if creds and isinstance(creds, dict):
        access_token = creds.get("access_token")
        expiry = creds.get("expiry_date")
        if expiry and isinstance(expiry, (int, float)):
            # Refresh via gcloud if token is expired or within 60s of expiry
            if (expiry / 1000) - time.time() < 60:
                access_token = None

    if not access_token:
        access_token = get_cli_access_token_from_gcloud()

    if not access_token:
        return {"error": "Gemini auth missing", "details": "No valid OAuth access token found"}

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

def get_copilot_usage():
    try:
        # Currently no public individual quota API, but we can check session usage
        proc = subprocess.run(
            ["copilot", "-p", "/usage", "--silent", "--allow-all", "--no-color"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if proc.returncode == 0:
            output = proc.stdout
            import re
            premium = re.search(r"Total usage est:\s+(\d+)\s+Premium", output)
            return {
                "status": "ok",
                "usage": premium.group(1) if premium else "0",
                "limit": "300 (Pro)" # Default for Pro users in 2026
            }
        return {"error": "Copilot usage check failed", "details": proc.stderr}
    except Exception as e:
        return {"error": "Failed to fetch Copilot usage", "details": str(e)}

# --- Main Interface ---

def print_header(title):
    print(f"\n{colorize(f'--- {title} ---', 'blue')}")

def display_usage():
    print(colorize("LLM Usage Monitor", "bold"))
    print(f"Checked at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # Claude
    print_header("Claude Code")
    claude = get_claude_usage()
    if claude.get("status") == "ok":
        data = claude["data"]
        for window, label in [("five_hour", "5-Hour"), ("seven_day", "7-Day")]:
            if stats := data.get(window):
                used = stats.get('utilization', 0)
                reset = format_reset_time(stats.get('resets_at'))
                print(f"  {label:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
    else:
        err = claude.get("error")
        details = shorten_error(claude.get("details", ""))
        print(f"  {colorize(err, 'red')} ({details})")

    # Gemini
    print_header("Gemini CLI")
    gemini = get_gemini_usage()
    if gemini.get("status") == "ok":
        print(f"  Tier: {colorize(gemini.get('tier', 'Unknown'), 'bold')}")
        for bucket in gemini.get("buckets", []):
            model = bucket.get("modelId", "unknown").split("/")[-1]
            rem = bucket.get("remainingFraction", 0)
            used = (1 - rem) * 100
            reset = format_reset_time(bucket.get("resetTime"))
            print(f"  {model:<8} [{draw_progress_bar(used)}] {used:>5.1f}% (Resets in {reset})")
    else:
        err = gemini.get("error")
        details = shorten_error(gemini.get("details", ""))
        print(f"  {colorize(err, 'red')} ({details})")

    # Kilo
    print_header("Kilo Code")
    kilo = get_kilo_usage()
    if kilo.get("status") == "ok":
        print(f"  Last 24h: {colorize(kilo['messages'], 'bold')} messages, Cost: ${colorize(kilo['cost'], 'bold')}")
    else:
        print(f"  {colorize(kilo['error'], 'red')} ({kilo.get('details', '')})")

    # Copilot
    print_header("GitHub Copilot")
    copilot = get_copilot_usage()
    if copilot.get("status") == "ok":
        used = int(copilot['usage'])
        limit = 300 # Assuming Pro limit
        pct = (used / limit) * 100 if limit > 0 else 0
        print(f"  Session  [{draw_progress_bar(pct)}] {used}/{limit} Premium Requests (Est.)")
    else:
        print(f"  {colorize(copilot['error'], 'red')} ({copilot.get('details', '')})")

    # OpenAI
    print_header("OpenAI Codex")
    openai = get_openai_usage()
    if openai.get("status") == "ok":
        data = openai["data"]
        plan = data.get("plan_type", "Unknown")
        print(f"  Plan: {colorize(plan, 'bold')}")
        rl = data.get("rate_limit", {})
        for window, label in [("primary_window", "Primary"), ("secondary_window", "Secondary")]:
            if stats := rl.get(window):
                used = stats.get('used_percent', 0)
                reset_secs = stats.get('reset_after_seconds', 0)
                reset = f"{reset_secs // 60}m" if reset_secs < 3600 else f"{reset_secs // 3600}h {(reset_secs % 3600) // 60}m"
                print(f"  {label:<8} [{draw_progress_bar(used)}] {used:>5}% (Resets in {reset})")
    else:
        print(f"  {colorize(openai['error'], 'red')} ({shorten_error(openai.get('hint', ''))})")

    print("\n" + "=" * 50 + "\n")

if __name__ == "__main__":
    try:
        display_usage()
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(1)
