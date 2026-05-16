#!/bin/bash
# Install script for LLM Usage Monitor

ADD_ALIAS=0
for arg in "$@"; do
    if [[ "$arg" == "--alias" ]]; then
        ADD_ALIAS=1
    fi
done

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
MONITOR_PATH="${SCRIPT_DIR}/monitor.py"

# Check if python3 is installed
if ! command -v python3 &> /dev/null; then
    echo "Error: python3 is not installed."
    exit 1
fi

# Make monitor.py executable
chmod +x "${MONITOR_PATH}"

# Link to a bin directory if possible
mkdir -p ~/.local/bin
ln -sf "${MONITOR_PATH}" ~/.local/bin/llm-usage

echo "Installation complete!"
echo "You can now run 'llm-usage' (if ~/.local/bin is in your PATH) or './monitor.py'"

if [[ "$ADD_ALIAS" -eq 1 ]]; then
    ALIAS_NAME="check_llm_usege"
    ALIAS_CMD="${MONITOR_PATH}"
    ALIAS_LINE="alias ${ALIAS_NAME}='${ALIAS_CMD}'"
    SHELL_RC="${HOME}/.bashrc"
    ALIAS_FILE="${HOME}/.bash_aliases"

    if [[ ! -f "$ALIAS_FILE" ]]; then
        touch "$ALIAS_FILE"
    fi

    if grep -q "^alias ${ALIAS_NAME}=" "$ALIAS_FILE"; then
        if ! grep -qF "${ALIAS_LINE}" "$ALIAS_FILE"; then
            sed -i "s|^alias ${ALIAS_NAME}=.*$|${ALIAS_LINE}|" "$ALIAS_FILE"
            echo "Updated alias in ${ALIAS_FILE}: ${ALIAS_NAME}"
        else
            echo "Alias already exists in ${ALIAS_FILE}: ${ALIAS_NAME}"
        fi
    else
        echo "" >> "$ALIAS_FILE"
        echo "${ALIAS_LINE}" >> "$ALIAS_FILE"
        echo "Added alias to ${ALIAS_FILE}: ${ALIAS_NAME}"
    fi

    if [[ ! -f "$SHELL_RC" ]]; then
        touch "$SHELL_RC"
    fi
    if ! grep -q "bash_aliases" "$SHELL_RC"; then
        echo "" >> "$SHELL_RC"
        echo "if [ -f ~/.bash_aliases ]; then . ~/.bash_aliases; fi" >> "$SHELL_RC"
    fi

    echo "Reload your shell or run: source ${SHELL_RC}"
fi
