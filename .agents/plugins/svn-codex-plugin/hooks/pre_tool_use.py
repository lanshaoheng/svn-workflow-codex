#!/usr/bin/env python3
"""Deny unconfirmed SVN write commands in Codex PreToolUse hooks."""

import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

WRITE_SUBCOMMANDS = {
    "commit", "ci",
    "update", "up",
    "changelist", "cl",
    "add",
    "delete", "del", "remove", "rm",
    "revert",
    "resolve",
    "switch",
    "merge",
    "propset", "propdel",
    "mkdir",
    "copy", "move",
}

WRITE_RE = re.compile(
    r"\bsvn\s+(?:ci|commit|up|update|changelist|cl|add|delete|del|remove|rm|"
    r"revert|resolve|switch|merge|propset|propdel|mkdir|copy|move)\b",
    re.IGNORECASE,
)


def normalize(command: str) -> str:
    return re.sub(r"\s+", " ", command).strip()


def is_svn_write(command: str) -> bool:
    if WRITE_RE.search(command):
        return True

    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()

    for index, token in enumerate(tokens):
        if token != "svn" and not token.endswith("/svn"):
            continue
        for candidate in tokens[index + 1:]:
            if candidate.startswith("-"):
                continue
            return candidate.lower() in WRITE_SUBCOMMANDS
    return False


def approval_paths(cwd: str) -> list[Path]:
    paths: list[Path] = []
    current = Path(cwd).resolve()
    for directory in [current, *current.parents]:
        paths.append(directory / ".codex" / "svn-workflow" / "confirmations.json")
        if (directory / ".svn").exists():
            break

    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        paths.append(Path(codex_home) / "svn-workflow" / "confirmations.json")
    paths.append(Path.home() / ".codex" / "svn-workflow" / "confirmations.json")

    unique: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path)
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def is_approved(command: str, cwd: str) -> bool:
    target = normalize(command)
    now = time.time()

    for path in approval_paths(cwd):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        for entry in data.get("approved", []):
            if not isinstance(entry, dict):
                continue
            if normalize(str(entry.get("command", ""))) != target:
                continue
            expires = entry.get("expires_at")
            if expires is None:
                return True
            try:
                if float(expires) > now:
                    return True
            except (TypeError, ValueError):
                continue
    return False


def deny(reason: str) -> None:
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
        "systemMessage": reason,
    }
    print(json.dumps(payload, ensure_ascii=False))


def main() -> None:
    try:
        event = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        return

    if event.get("hook_event_name") != "PreToolUse":
        return

    tool_input = event.get("tool_input") or {}
    command = tool_input.get("command")
    if not isinstance(command, str) or not is_svn_write(command):
        return

    cwd = event.get("cwd") or os.getcwd()
    if is_approved(command, cwd):
        return

    deny(
        "SVN 写操作需要明确确认。请先展示精确命令和计划，等待用户确认后，"
        "把完全相同的命令写入工作副本 .codex/svn-workflow/confirmations.json，"
        "再重试该命令。确认标记 5 分钟内有效。"
    )


if __name__ == "__main__":
    main()
