#!/bin/bash
# Wrapper to run the LLM Usage Monitor
# Usage: ./limit-display.sh [provider] [--live] [--interval SECONDS] [--provider NAME]

# Determine the directory where this script is located
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Run the monitor script passing all arguments
python3 "$DIR/monitor.py" "$@"
