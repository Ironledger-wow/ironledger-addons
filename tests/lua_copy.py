"""The scanner `tests/test_lua_copy.py` runs on the addons' Lua: the string literals a line holds once its
`--` comment is stripped, and the two copy rules checked on them.

It reads quoted strings on one line. `--[[ ]]` block comments and `[[ ]]` long strings are not handled:
the addons use neither for printed text.
"""
from __future__ import annotations

import pathlib
import re

EM_DASH = "—"
_LUA_STRING = re.compile(r"""(['"])((?:\\.|(?!\1)[^\\\n])*)\1""")
_DOC_REF = re.compile(r"\bADRs?\s*[0-9]+|\bPLAT-[0-9]+")


def strip_line_comment(line: str) -> str:
    """The line up to its first `--` that is outside a quoted string."""
    quote: str | None = None
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "-" and line.startswith("--", i):
            return line[:i]
        i += 1
    return line


def lua_strings(path: pathlib.Path) -> set[str]:
    """Every quoted string literal in a Lua file, comments stripped."""
    out: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        out.update(m.group(2) for m in _LUA_STRING.finditer(strip_line_comment(line)))
    return out


def em_dashes(strings) -> list[str]:
    """The strings that hold an em dash, but not a bare em dash: that is the "no value" placeholder in a
    cell, with no sentence to rewrite."""
    return sorted(s for s in strings if EM_DASH in s and s.strip() != EM_DASH)


def doc_refs(strings) -> list[str]:
    """Each internal document reference (`ADR 0388`, `ADRs 12`, `PLAT-0012`) the strings hold."""
    return sorted(m.group() for s in strings for m in _DOC_REF.finditer(s))
