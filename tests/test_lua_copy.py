"""The copy rules every Ironledger repository shares, on the addons' own Lua (issue #7).

What an addon prints is read by the player, so two of the shared copy rules apply to its string literals:
no em dash (U+2014), and no internal document reference (an ADR or PLAT- number). Comments are
documentation, not copy, and cite decisions freely: every `--` line comment is stripped first.

These scans ran in `ironledger` against the addons at its pin (Ironledger ADR 0291), so a regression
showed up only after a release here. They run here now, on `addons/` as it stands. No baseline: the
addons hold no offending string, and must stay clean.
"""
from __future__ import annotations

import pathlib

import pytest

from tests.lua_copy import doc_refs, em_dashes, lua_strings, strip_line_comment

ADDONS = pathlib.Path(__file__).resolve().parents[1] / "addons"
LUA_FILES = sorted(ADDONS.rglob("*.lua"))
LUA_IDS = [p.relative_to(ADDONS).as_posix() for p in LUA_FILES]


def test_the_scan_reaches_every_addon_and_the_libraries():
    folders = {p.relative_to(ADDONS).parts[0] for p in LUA_FILES}
    expected = {p.name for p in ADDONS.iterdir() if p.is_dir() and any(p.rglob("*.lua"))}
    assert folders == expected and "Libs" in folders


@pytest.mark.parametrize("path", LUA_FILES, ids=LUA_IDS)
def test_no_addon_prints_an_em_dash(path):
    hits = em_dashes(lua_strings(path))
    assert not hits, (
        f"{path.relative_to(ADDONS)} prints an em dash: {hits}. Rewrite it: a colon, a comma, a full "
        "stop or parentheses all work.")


@pytest.mark.parametrize("path", LUA_FILES, ids=LUA_IDS)
def test_no_addon_prints_an_internal_doc_reference(path):
    hits = doc_refs(lua_strings(path))
    assert not hits, f"{path.relative_to(ADDONS)} prints an internal document reference: {hits}"


# -- the scanner itself ---------------------------------------------------------------------------

def _lua(tmp_path, text: str) -> pathlib.Path:
    path = tmp_path / "Fixture.lua"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_printed_em_dash_is_found_and_one_in_a_comment_is_not(tmp_path):
    path = _lua(tmp_path, (
        '-- a comment — is documentation\n'
        'print("Scan done — 3 items")  -- and so is this — one\n'
        "local s = 'plain'\n"))
    assert em_dashes(lua_strings(path)) == ["Scan done — 3 items"]


def test_a_bare_em_dash_placeholder_and_an_en_dash_are_not_violations():
    assert em_dashes({"—", " — ", "1–5"}) == []


def test_a_printed_doc_reference_is_found_and_one_in_a_comment_is_not(tmp_path):
    path = _lua(tmp_path, (
        'local x = 1  -- ADR 0323 R2: a comment\n'
        'print("Fixed per ADR 0388")\n'
        "print('see PLAT-0012 D2')\n"
        'print("ADRs 12 and 13")\n'))
    assert doc_refs(lua_strings(path)) == ["ADR 0388", "ADRs 12", "PLAT-0012"]


@pytest.mark.parametrize("text", ["BADR 12", "ADRENALINE 3", "PLATE-12", "Platinum 4"])
def test_a_lookalike_is_not_a_doc_reference(text):
    assert doc_refs({text}) == []


def test_a_comment_marker_inside_a_string_is_kept():
    assert strip_line_comment('print("a -- b") -- c') == 'print("a -- b") '
    assert strip_line_comment("print('it\\'s -- fine') -- c") == "print('it\\'s -- fine') "


def test_an_escaped_quote_stays_inside_its_string(tmp_path):
    path = _lua(tmp_path, 'print("say \\"hi\\" — now")\n')
    assert em_dashes(lua_strings(path)) == ['say \\"hi\\" — now']
