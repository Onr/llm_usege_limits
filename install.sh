#!/bin/bash
# Install script for LLM Usage Monitor

# Check if python3 is installed
if ! command -v python3 &> /dev/null; then
    echo "Error: python3 is not installed."
    exit 1
fi

# Make monitor.py executable
chmod +x monitor.py

# Link to a bin directory if possible
mkdir -p ~/.local/bin
ln -sf "$(pwd)/monitor.py" ~/.local/bin/llm-usage

echo "Installation complete!"
echo "You can now run 'llm-usage' (if ~/.local/bin is in your PATH) or './monitor.py'"
