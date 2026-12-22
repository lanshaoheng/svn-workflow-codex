"""Render escaped, per-line syntax spans from the bundled Pygments lexers."""
from __future__ import annotations

import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
from pygments.lexers import get_lexer_for_filename
from pygments.token import Token
from pygments.util import ClassNotFound


def token_class(token: object) -> str:
    for group, name in (
        (Token.Comment, "comment"), (Token.Literal.String, "string"),
        (Token.Literal.Number, "number"), (Token.Name.Function, "function"),
        (Token.Name.Class, "type"), (Token.Name.Builtin, "type"),
        (Token.Keyword.Type, "type"), (Token.Keyword, "keyword"),
        (Token.Name.Tag, "tag"), (Token.Name.Attribute, "attribute"),
        (Token.Name.Decorator, "function"), (Token.Operator, "operator"),
        (Token.Error, "error"),
    ):
        if token in group:
            return "syn-" + name
    return ""


def highlight_lines(filename: str, lines: list[str]) -> tuple[str, list[str]]:
    try:
        lexer = get_lexer_for_filename(filename, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return "Plain text", [html.escape(line) for line in lines]
    source = "\n".join(lines)
    rendered: list[list[str]] = [[]]
    position = 0

    def append(value: str, css: str = "") -> None:
        for index, part in enumerate(value.split("\n")):
            if index:
                rendered.append([])
            if part:
                escaped = html.escape(part)
                rendered[-1].append(f'<span class="{css}">{escaped}</span>' if css else escaped)

    try:
        for offset, token, value in lexer.get_tokens_unprocessed(source):
            if offset > position:
                append(source[position:offset])
            end = min(offset + len(value), len(source))
            if end > position:
                append(source[max(offset, position):end], token_class(token))
            position = max(position, end)
        append(source[position:])
    except Exception:
        return "Plain text", [html.escape(line) for line in lines]
    result = ["".join(parts) for parts in rendered]
    if len(result) != len(lines):
        return "Plain text", [html.escape(line) for line in lines]
    return lexer.name, result
