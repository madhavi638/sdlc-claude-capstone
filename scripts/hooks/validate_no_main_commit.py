#!/usr/bin/env python3
import json
import subprocess
import sys


def current_branch() -> str:
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def main() -> None:
    # The hook receives the tool input as JSON on stdin when invoked by Claude Code
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, EOFError):
        sys.exit(0)

    tool_input = payload.get("tool_input", {})
    command = tool_input.get("command", "")

    # Only act when the bash command is a git commit
    tokens = command.strip().split()
    if not (len(tokens) >= 2 and tokens[0] == "git" and tokens[1] == "commit"):
        sys.exit(0)

    branch = current_branch()
    if branch == "main":
        print("BLOCKED: Direct commits to main are not allowed.")
        sys.exit(1)


if __name__ == "__main__":
    main()
