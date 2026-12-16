"""ironledger-addons #26 (after #24): the rows below a host step's command box follow the box's height
as the client lays it out. A multi-line EditBox grows to fit its wrapped text when it is drawn, by its
own line breaks, which no measure in the addon can predict; the window lays the rows out again when
the box's size changes. A box that stays at two lines keeps the two-line pitch it always had.

The real addon runs over the mock client (`tests/wow_addon_harness.py`); `editbox_drawn` stands in for
the client growing a box, to the height a spec names."""
from __future__ import annotations

from tests import suite_defaults
from tests.wow_addon_harness import load_addon

LONG = ("IRONLEDGER_DB_PATH=$HOME/.local/share/ironledger/ironledger/release/data/auctions.db "
        "scripts/dev python -m ironledger.ingest.outside.quest_overlay --game wowf")
SHORT = "run-b"
GROWN = 72          # six lines: more than the harness's 6 px a character makes of LONG (four)
PITCH = 26          # how far the next row sits below a box's top, for a box of two lines or fewer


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
    found = None
    for i in range(1, len(frames) + 1):
        f = frames[i]
        if f._kind == "FontString" and isinstance(f._text, str) and f._text.startswith(prefix):
            found = f
    if found is None:
        raise AssertionError(f"no line starting {prefix!r}")
    return found


def top(f):
    return f.GetPoint(f, 1)[4]


def bottom(b):
    return top(b) - b.GetHeight(b)

def test_the_row_below_a_box_the_client_grows_starts_below_it():
    a = booted(LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, GROWN)
    assert top(line_starting(a, "Item icons")) < bottom(b)

def test_the_first_step_starts_below_an_all_box_the_client_grows():
    a = booted(SHORT + "-first", all_command=LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, GROWN)
    assert top(line_starting(a, "Quest chain links")) < bottom(b)

def test_every_row_below_moves_with_the_box():
    a = booted(LONG)
    b = box(a, LONG)
    last = box(a, SHORT)
    before = top(last)
    a.editbox_drawn(b, GROWN)
    assert top(last) < before
    assert top(last) < bottom(b)

def test_the_window_grows_to_hold_a_box_the_client_grows():
    a = booted(LONG)
    w = a.g.Ironledger_WalkFrame
    before = w.GetHeight(w)
    a.editbox_drawn(box(a, LONG), GROWN)
    assert w.GetHeight(w) > before

def test_a_box_of_two_lines_keeps_the_two_line_pitch():
    a = booted(LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, 24)
    assert top(line_starting(a, "Item icons")) == top(b) - PITCH

def test_a_box_drawn_twice_lays_the_rows_out_from_its_last_height():
    a = booted(LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, GROWN)
    a.editbox_drawn(b, 36)
    assert top(line_starting(a, "Item icons")) == top(b) - (36 + BORDER + GAP)


# ── #29: the row below a grown box starts below the box's border, not the box ────────────────────
BORDER = 5          # the input-box border art sits 5 px outside the box on every side
GAP = 4             # the space between the border's bottom and the next row's top


def test_the_row_below_a_grown_box_starts_below_its_border_29():
    """#29: in game the grown box's bottom border ran along the top of "Item icons". The next row's
    top is the border's 5 px and a gap below the box's bottom."""
    a = booted(LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, GROWN)
    assert top(line_starting(a, "Item icons")) <= bottom(b) - BORDER - GAP


def test_a_box_one_pixel_past_two_lines_clears_its_border_29():
    """#29: the border rule holds from the first grown height on, not only for tall boxes."""
    a = booted(LONG)
    b = box(a, LONG)
    a.editbox_drawn(b, 25)
    assert top(line_starting(a, "Item icons")) <= bottom(b) - BORDER - GAP
