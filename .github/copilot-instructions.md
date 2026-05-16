# Copilot instructions

## Commands
- Install: `./install.sh`
- Run (one-shot): `./limit-display.sh` or `python3 monitor.py` or `npm run start` or `npx monitor`
- Live dashboard: `./limit-display.sh --live [--interval SECONDS]`

## Architecture (big picture)
- `monitor.py` is the single CLI entrypoint. It gathers usage from multiple providers, normalizes it into a snapshot, then renders either a one-shot report or a live, multi-column dashboard.
- Provider fetchers are isolated: Claude and OpenAI hit provider HTTP usage endpoints; Gemini uses Code Assist APIs with OAuth/gcloud fallback; Copilot shells out to the `copilot` CLI in a PTY to run `/usage`; Kilo shells out to `kilo stats`.
- Shell wrappers are thin: `limit-display.sh` just forwards args to `monitor.py`. `install.sh` makes `monitor.py` executable and symlinks it to `~/.local/bin/llm-usage`. `package.json` exposes the CLI as `monitor` for `npx`.

## Key conventions
- Provider functions return either `{"status": "ok", ...}` or `{"error": "...", "details"/"hint": "..."}`; rendering functions assume this shape.
- Auth inputs are local files/CLI tokens: `~/.claude/.credentials.json`, `~/.gemini/oauth_creds.json` (fallback to `gcloud auth print-access-token`), `~/.codex/auth.json`; Gemini also uses `GOOGLE_CLOUD_PROJECT`/`GOOGLE_CLOUD_PROJECT_ID` when present.
- Copilot usage is obtained by running `/usage` inside a PTY and is cached for 120s during `--live` refresh to avoid repeated CLI startups.
- Live mode is a redraw loop that clears the terminal and re-renders cards; `--interval` is clamped to a minimum of 2 seconds.
