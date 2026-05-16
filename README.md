# Usage limits monitor tool
This tool helps you monitor your usage across different LLM providers like Gemini, Claude, and OpenAI.

## Installation
Run:
```bash
./install.sh
```
Optional (adds a bash alias named `check_llm_usege`):
```bash
./install.sh --alias
```
This writes to `~/.bash_aliases` and ensures `~/.bashrc` sources it.

## Usage
Run:
```bash
./limit-display.sh
```
or
```bash
python3 monitor.py
```
or
```bash
npx monitor
```

Filter to a single provider:
```bash
python3 monitor.py openai
```
or
```bash
python3 monitor.py --provider openai
```

With the alias enabled:
```bash
check_llm_usege openai
```

For live monitor:
```bash
./limit-display.sh --live
```
