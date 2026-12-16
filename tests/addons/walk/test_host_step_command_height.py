"""ironledger-addons #24: a host step's command box is as tall as its command once wrapped, and the
row below it starts below it, so a command that wraps to three lines or more never covers the next
row. A command that fits in two lines keeps the two-line pitch it always had.

The real addon runs over the mock client (`tests/wow_addon_harness.py`), which wraps a FontString's
text at its width, 6 px a character and 12 px a line."""
from __future__ import annotations

import math

from tests import suite_defaults
from tests.wow_addon_harness import load_addon

BOX_WIDTH = 292
LONG = ("IRONLEDGER_DB_PATH=$HOME/.local/share/ironledger/ironledger/release/data/auctions.db "
        "scripts/dev python -m ironledger.ingest.outside.quest_overlay --game wowf")
SHORT = "run-b"


def booted(first_command, all_command=None):
    a = load_addon(client="forever", ironledger_walk=True, cvars={"agentUID": suite_defaults.GAME})
    all_line = f'all = "{all_command}",' if all_command else ""
    a.lua.execute(f"""
Ironledger_WalkHostSteps = {{
    ["{suite_defaults.GAME}"] = {{
        game = "{suite_defaults.GAME}",
        {all_line}
        steps = {{
            {{ id = "a", title = "Quest chain links", command = "{first_command}" }},
            {{ id = "b", title = "Item icons", command = "{SHORT}" }},
        }},
    }},
}}
Ironledger_Walk.buildHostSteps()
""")
    return a


def box(a, command):
    for b in a.edit_boxes():
        if b._text == command:
            return b
    raise AssertionError(f"no command box shows {command!r}")


def line_starting(a, prefix):
    frames = a.g._MOCK_FRAMES
    for i in range(1, len(frames) + 1):
        f = frames[i]
        if f._kind == "FontString" and isinstance(f._text, str) and f._text.startswith(prefix):
            return f
    raise AssertionError(f"no line starting {prefix!r}")


def top(f):
    return f.GetPoint(f, 1)[4]


def wrapped_height(command):
    return 12 * math.ceil(6 * len(command) / BOX_WIDTH)


def test_a_long_command_box_is_as_tall_as_its_wrapped_text():
    a = booted(LONG)
    b = box(a, LONG)
    assert wrapped_height(LONG) > 24          # the command wraps to more than two lines
    assert b.GetHeight(b) >= wrapped_height(LONG)


def test_the_row_below_a_long_command_starts_below_its_box():
    a = booted(LONG)
    b = box(a, LONG)
    below = line_starting(a, "Item icons")
    assert top(below) <= top(b) - max(b.GetHeight(b), wrapped_height(LONG))


def test_a_long_all_command_pushes_the_first_step_below_it():
    a = booted(SHORT + "-first", all_command=LONG)
    b = box(a, LONG)
    below = line_starting(a, "Quest chain links")
    assert top(below) <= top(b) - max(b.GetHeight(b), wrapped_height(LONG))


def test_a_command_that_fits_two_lines_keeps_the_two_line_pitch():
    a = booted(SHORT + "-first")
    b = box(a, SHORT + "-first")
    below = line_starting(a, "Item icons")
    assert top(b) - top(below) == 26


def test_the_window_still_reaches_the_last_box():
    a = booted(LONG)
    f = a.g.Ironledger_WalkFrame
    last = box(a, SHORT)
    assert f.GetHeight(f) >= -(top(last) - last.GetHeight(last))
