"""Red-phase specs for ADR 0629 (the Ironledger_Walk window is drawn with the client's own frame),
authored by red-phase (ADR 0139) from the synthesized plan (`0629_red_plan.md`).

The real addon runs over the mock WoW client (`tests/wow_addon_harness.py`). The harness's
`ButtonFrameTemplate` stand-in (ADR 0630) is reused; this pass adds the `ColoredProgressBarTemplate`
and `MiniMapButtonTemplate` stand-ins, Texture path recording and the readers `Addon.textures /
texture_paths / bar_label / bar_fill / bar_fill_calls`.

Tags: `[RED]` fails until the feature exists (the widget or template is missing); `[GUARD]` passes
now and must stay green once the feature lands. The skills bar's blue fill, the portrait, the
input border art and the minimap ring are checked in game; the specs see only which templates and
textures were asked for.

The old per-row running line "Read N of M, stored S" no longer exists: the bar shows "N of M" and
`ui[id].storedText` shows "Stored S" (the walk's `captured`), both only while the walk is active
(`running`, `paused` or `paused_combat`). `alreadyText` is still set on every refresh and is shown
exactly when the bar is hidden.
"""
from __future__ import annotations

import math
import re

import pytest

from tests.addons.walk.test_ironledger_walk import (
    ZERO_SKIPS, combat, cw, drain, flush, lua_literal, next_session, stage as stage_item,
    state_word, stored_db, window_shown)
from tests.addons.walk.test_ironledger_walk import click as item_click
from tests.addons.walk.test_native_walks import (
    ALL_CURRENT_STEPS, all_texts, big_challenges, boot, booted, box_for, click, edit_boxes,
    fontstring_starting, hide, lua, point, refresh, run_to_end, selection, show,
    stage as stage_native, tick, with_steps)

ICON = "Interface\\Icons\\INV_Misc_Note_01"
BORDER = "Interface\\Common\\Common-Input-Border-"
BORDER_PIECES = sorted(BORDER + s for s in ("TL", "TR", "T", "BL", "BR", "B", "L", "R", "M"))
RING = "Interface\\Minimap\\MiniMap-TrackingBorder"
DISC = "Interface\\Minimap\\UI-Minimap-Background"
BLUE = 3                                  # ColoredProgressBarMixin.ColorType.Blue
NATIVE = ["legacy_trees", "legacy_challenges", "item_list", "macro_icons"]


# ── helpers ──────────────────────────────────────────────────────────────────────
def shown(w) -> bool:
    return bool(w.IsShown(w))


def text(w):
    return w.GetText(w)


def row(a, kid):
    return a.g.Ironledger_Walk.ui[kid]


def bar_of(a, kid):
    b = row(a, kid).bar
    assert b is not None, "ui[%r].bar is missing: no ColoredProgressBarTemplate bar was built" % kid
    return b


def stored_of(a, kid):
    s = row(a, kid).storedText
    assert s is not None, "ui[%r].storedText is missing" % kid
    return s


def vis(a, kid):
    """(bar shown, alreadyText shown, storedText shown)."""
    return (shown(bar_of(a, kid)), shown(row(a, kid).alreadyText), shown(stored_of(a, kid)))


def window(a):
    f = a.g.Ironledger_WalkFrame
    assert f._template == "ButtonFrameTemplate", "Ironledger_WalkFrame is %r" % f._template
    return f


def inset(a):
    return window(a).Inset


FOREIGN_LUA = """
FOREIGN = FOREIGN or {}
function FOREIGN_REGISTER(kid, st)
    FOREIGN[kid] = st
    return Ironledger_Walk.register({ id = kid, title = kid, list = function() return "1,2,3" end,
        api = {
            start = function() return true end, pause = function() return true end,
            resume = function() return true end, stop = function() return true end,
            state = function() local c = {} for k, v in pairs(FOREIGN[kid]) do c[k] = v end return c end,
        } })
end
"""


def lit(v):
    return "nil" if v is None else lua_literal(v)


def foreign(a, kid="zero", **state):
    """Register a foreign kind whose `api.state()` reads a table the spec mutates (`set_state`)."""
    base = {"state": "running", "total": 10, "alreadyStored": 0, "captured": 2, "finished": 2,
            "remaining": 8, "activeSeconds": 40, "skipped": dict(ZERO_SKIPS)}
    base.update(state)
    a.lua.execute(FOREIGN_LUA)
    ok = a.lua.eval("function() return FOREIGN_REGISTER(%r, %s) end" % (kid, lit(base)))()
    assert ok is True
    return kid


def set_state(a, kid, **kw):
    for k, v in kw.items():
        a.lua.execute("FOREIGN[%r][%r] = %s" % (kid, k, lit(v)))


def show_window(a):
    a.run_slash("/walk")
    assert window_shown(a)


def finite_calls(a, kid):
    calls = a.bar_fill_calls(bar_of(a, kid))
    return all(isinstance(c, (int, float)) and math.isfinite(c) and 0 <= c <= 1 for c in calls)


# ══════════════════════════════════════════════════════════════════════════════
# D3: the Skills bar
# ══════════════════════════════════════════════════════════════════════════════
def test_bar_fill_is_zero_not_nan_when_total_is_zero():
    """[RED] 0 of 0 never feeds NaN to SetFillPercent (the stand-in raises on it)."""
    a = cw()
    foreign(a, "zero", state="running", finished=0, total=0, captured=0)
    a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "zero")
    assert a.bar_fill(b) == 0
    assert a.bar_label(b) == "0 of 0"
    assert shown(b)
    assert text(stored_of(a, "zero")) == "Stored 0"
    assert finite_calls(a, "zero")


def test_bar_fill_is_clamped_when_finished_exceeds_total():
    """[RED] an over-read never overfills; the label keeps the reported numbers."""
    a = cw()
    foreign(a, "over", state="running", finished=12, total=10, captured=12)
    a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "over")
    assert a.bar_fill(b) == 1.0
    assert a.bar_label(b) == "12 of 10"
    assert finite_calls(a, "over")


def test_bar_is_full_and_still_shown_when_finished_equals_total_while_running():
    """[RED] state, not fraction, drives visibility."""
    a = cw()
    foreign(a, "full", state="running", finished=10, total=10, captured=10)
    a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "full")
    assert a.bar_fill(b) == 1.0
    assert a.bar_label(b) == "10 of 10"
    assert shown(b) and not shown(row(a, "full").alreadyText)


def test_large_counts_label_plain_integers():
    """[RED] "%d of %d": no grouping, no decimals."""
    a = cw()
    foreign(a, "big", state="running", finished=12345, total=200000, captured=7)
    a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "big")
    assert a.bar_label(b) == "12345 of 200000"
    assert a.bar_fill(b) == pytest.approx(0.061725)
    assert text(stored_of(a, "big")) == "Stored 7"


def test_native_walk_bar_label_and_stored_text_after_one_batch():
    """[RED] 0377 D5 as amended: "10 of 201" on the bar and "Stored 10" beside it replace the old
    "Read 10 of 201, stored 10" line; the compact row stays compact."""
    a = boot()
    big_challenges(a)
    refresh(a)
    ui = row(a, "legacy_challenges")
    assert text(ui.alreadyText) == "Stored on this build: 0"
    assert shown(ui.alreadyText)
    click(a, "Start", "legacy_challenges")
    tick(a)
    refresh(a)
    b = bar_of(a, "legacy_challenges")
    assert a.bar_label(b) == "10 of 201"
    assert a.bar_fill(b) == pytest.approx(10 / 201)
    assert text(stored_of(a, "legacy_challenges")) == "Stored 10"
    assert shown(b) and shown(stored_of(a, "legacy_challenges"))
    assert not shown(ui.alreadyText)
    assert "Read 10 of 201" not in " ".join(all_texts(a))
    assert not any(t.startswith("Read ") for t in all_texts(a))
    assert ui.skipsText is None
    assert row(a, "item_tooltips").skipsText is not None


ACTIVE_STATES = [("running", True), ("paused", True), ("paused_combat", True),
                 ("idle", False), ("stopped", False), ("done", False),
                 ("no_answer", False), ("unavailable", False)]


@pytest.mark.parametrize("state,active", ACTIVE_STATES)
def test_bar_visible_for_every_active_state_and_hidden_for_every_other(state, active):
    """[RED] shown iff running, paused or paused by combat; the stored text line is the mirror."""
    a = cw()
    foreign(a, "fk", state=state, finished=5, total=10, captured=4)
    a.g.Ironledger_Walk.Refresh()
    assert vis(a, "fk") == (active, not active, active)


@pytest.mark.parametrize("state", [None, "bogus"])
def test_unknown_or_nil_state_hides_the_bar_without_error(state):
    """[RED] an unrecognised state is not active; Refresh does not raise."""
    a = cw()
    foreign(a, "fk", state="idle")
    set_state(a, "fk", state=state)
    a.g.Ironledger_Walk.Refresh()
    a.g.Ironledger_Walk.Refresh()
    assert vis(a, "fk") == (False, True, False)
    assert a.error_handler_calls() == []


def test_stop_hides_bar_and_restores_the_stored_text_with_no_stale_read_text():
    """[RED] Stop returns the row to its text line; a restart shows a fresh bar."""
    a = boot()
    big_challenges(a)
    refresh(a)
    click(a, "Start", "legacy_challenges")
    tick(a)
    refresh(a)
    assert vis(a, "legacy_challenges") == (True, False, True)
    click(a, "Stop", "legacy_challenges")
    refresh(a)
    ui = row(a, "legacy_challenges")
    n = a.ironledger_walk_view("legacy_challenges")["alreadyStored"]
    assert vis(a, "legacy_challenges") == (False, True, False)
    assert text(ui.alreadyText) == "Stored on this build: %d" % n
    assert " of " not in text(ui.alreadyText)
    click(a, "Start", "legacy_challenges")
    tick(a)
    refresh(a)
    assert vis(a, "legacy_challenges") == (True, False, True)
    assert re.fullmatch(r"\d+ of 201", a.bar_label(bar_of(a, "legacy_challenges")))


def test_non_compact_row_keeps_already_stored_and_skips_and_gets_its_own_bar():
    """[RED] the item row (with skip counts) also carries a bar of its own."""
    a = cw([100, 101])
    stage_item(a, 100)
    stage_item(a, 101, cached=False)
    a.g.Ironledger_Walk.Refresh()
    ui = row(a, "item_tooltips")
    assert shown(ui.alreadyText) and text(ui.alreadyText) == "Already stored: 0"
    assert not shown(bar_of(a, "item_tooltips"))
    item_click(a, "Start")
    flush(a)
    a.g.Ironledger_Walk.Refresh()
    assert shown(bar_of(a, "item_tooltips"))
    assert ui.skipsText is not None and shown(ui.skipsText)
    assert not shown(ui.alreadyText)
    assert not a.same(bar_of(a, "item_tooltips"), bar_of(a, "legacy_challenges"))


def test_each_walk_has_its_own_independent_bar():
    """[RED] one bar per registered kind: ColoredProgressBarTemplate, 160 wide, built blue once."""
    a = cw()
    foreign(a, "A", state="running", finished=5, total=10, captured=5)
    foreign(a, "B", state="idle", finished=0, total=0, captured=0)
    foreign(a, "C", state="paused", finished=2, total=4, captured=2)
    a.g.Ironledger_Walk.Refresh()
    kinds = a.g.Ironledger_Walk.kinds
    ids = [kinds[i].id for i in range(1, len(kinds) + 1)]
    bars = [bar_of(a, k) for k in ids]
    for b in bars:
        assert b._template == "ColoredProgressBarTemplate"
        assert b.GetWidth(b) == 160
        assert b._colorType == BLUE
    for i, b in enumerate(bars):
        for other in bars[i + 1:]:
            assert not a.same(b, other)
    assert (a.bar_fill(bar_of(a, "A")), a.bar_label(bar_of(a, "A"))) == (0.5, "5 of 10")
    assert (a.bar_fill(bar_of(a, "C")), a.bar_label(bar_of(a, "C"))) == (0.5, "2 of 4")
    assert shown(bar_of(a, "A")) and shown(bar_of(a, "C")) and not shown(bar_of(a, "B"))
    assert a.bar_fill_calls(bar_of(a, "B")) == []


def test_bar_is_created_blue_once_and_never_labelled_while_the_walk_was_never_active():
    """[RED] no "nil of nil"; the colour is set at build, not on every refresh."""
    a = cw()
    foreign(a, "idle1", state="idle", finished=0, total=0, captured=0)
    for _ in range(5):
        a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "idle1")
    assert a.bar_label(b) is None
    calls = b._colorTypeCalls
    assert [calls[i] for i in range(1, len(calls) + 1)] == [BLUE]
    assert not shown(b)


def test_only_the_running_kinds_bar_shows_other_rows_stay_on_their_text_line():
    """[RED] one walk at a time: every other row keeps its stored-count text."""
    a = boot(ids=[100])
    stage_item(a, 100)
    big_challenges(a)
    refresh(a)
    click(a, "Start", "legacy_challenges")
    tick(a)
    refresh(a)
    kinds = a.g.Ironledger_Walk.kinds
    for i in range(1, len(kinds) + 1):
        k = kinds[i].id
        if k == "legacy_challenges":
            assert vis(a, k) == (True, False, True), k
        else:
            assert vis(a, k) == (False, True, False), k


def test_bar_follows_the_walk_state_machine():
    """[RED] idle, running, paused, resumed, stopped, running again, done."""
    a = cw([100, 101, 102, 103])
    stage_item(a, 100)
    stage_item(a, 101)
    stage_item(a, 102, cached=False)
    stage_item(a, 103, cached=False)
    a.run_slash("/walk")
    refresh = a.g.Ironledger_Walk.Refresh
    refresh()
    assert vis(a, "item_tooltips") == (False, True, False)
    item_click(a, "Start")
    flush(a)
    refresh()
    assert vis(a, "item_tooltips") == (True, False, True)
    item_click(a, "Pause")
    refresh()
    assert state_word(a) == "Paused"
    assert vis(a, "item_tooltips") == (True, False, True)
    item_click(a, "Pause")
    refresh()
    assert state_word(a) == "Running"
    assert vis(a, "item_tooltips") == (True, False, True)
    item_click(a, "Stop")
    refresh()
    assert vis(a, "item_tooltips") == (False, True, False)
    item_click(a, "Start")
    refresh()
    assert vis(a, "item_tooltips") == (True, False, True)
    a.item_data_load_result(102, False)
    a.item_data_load_result(103, False)
    drain(a)
    refresh()
    assert a.walk_state()["state"] == "done"
    assert vis(a, "item_tooltips") == (False, True, False)
    assert text(row(a, "item_tooltips").alreadyText)


def test_combat_pause_keeps_the_bar_and_a_manual_pause_kept_through_combat_exit_does_too():
    """[RED] a combat pause is a pause: the bar stays."""
    a = cw([100])
    stage_item(a, 100, cached=False)
    item_click(a, "Start")
    flush(a)
    combat(a, True)
    flush(a, 2)
    a.g.Ironledger_Walk.Refresh()
    assert state_word(a) == "Paused (combat)"
    assert vis(a, "item_tooltips") == (True, False, True)
    item_click(a, "Pause")
    combat(a, False)
    a.g.Ironledger_Walk.Refresh()
    assert a.walk_state()["state"] == "paused"
    assert vis(a, "item_tooltips") == (True, False, True)


def test_bar_fill_and_label_follow_the_walk_every_tick_without_a_click():
    """[RED] the open window's own ticker repaints the bar (0377 D5)."""
    a = cw([100, 101, 102, 103])
    stage_item(a, 100)
    stage_item(a, 101)
    stage_item(a, 102, cached=False)
    stage_item(a, 103, cached=False)
    a.run_slash("/walk")
    item_click(a, "Start")
    seen = []
    for _ in range(6):
        flush(a)
        if a.walk_state()["state"] not in ("running", "paused_combat"):
            break
        b = bar_of(a, "item_tooltips")
        label = a.bar_label(b)
        m = re.fullmatch(r"(\d+) of 4", label or "")
        assert m, label
        n = int(m.group(1))
        assert a.bar_fill(b) == pytest.approx(n / 4)
        assert n <= a.walk_state()["finished"]
        seen.append(n)
    assert seen == sorted(seen)
    assert max(seen) > 0


def test_finishing_a_walk_hides_the_bar_and_restores_the_stored_line_with_the_final_count():
    """[RED] done: text line back, with the count the walk stored."""
    a = boot()
    stage_native(a, "legacy_challenges")
    refresh(a)
    click(a, "Start", "legacy_challenges")
    run_to_end(a, "legacy_challenges")
    refresh(a)
    assert a.ironledger_walk_view("legacy_challenges")["state"] == "done"
    assert vis(a, "legacy_challenges") == (False, True, False)
    assert text(row(a, "legacy_challenges").alreadyText) == "Stored on this build: 2"


def test_a_hidden_window_catches_up_on_reopen_with_the_right_bar_visibility():
    """[RED] no Refresh call: OnShow repaints the bar."""
    a = cw([100])
    stage_item(a, 100, cached=False)
    a.run_slash("/walk")
    a.start_walk()
    flush(a, 2)
    a.run_slash("/walk")                                   # hide
    a.stop_walk()
    a.run_slash("/walk")                                   # reopen
    assert vis(a, "item_tooltips") == (False, True, False)
    a.run_slash("/walk")                                   # hide
    a.start_walk()
    a.run_slash("/walk")
    assert shown(bar_of(a, "item_tooltips"))
    assert re.fullmatch(r"\d+ of 1", a.bar_label(bar_of(a, "item_tooltips")))


@pytest.mark.parametrize("finished", [True, False])
def test_a_fresh_boot_opens_with_the_bar_hidden(finished):
    """[RED] no session starts running without a click: a finished or a partial walk boots idle."""
    a = cw([100, 101])
    stage_item(a, 100)
    stage_item(a, 101, cached=finished)
    item_click(a, "Start")
    flush(a, 2)
    if finished:
        drain(a)
    else:
        a.stop_walk()
    b = next_session(a, [100, 101])
    b.run_slash("/walk")
    assert vis(b, "item_tooltips") == (False, True, False)
    assert text(row(b, "item_tooltips").alreadyText) == "Already stored: %d" % (2 if finished else 1)


def test_repeated_refresh_and_reopen_never_create_more_frames():
    """[RED] building is once: one bar per kind, one window, a steady frame count."""
    a = cw()
    a.run_slash("/walk")
    base_tickers = a.active_ticker_count()
    kinds = a.g.Ironledger_Walk.kinds
    n_kinds = len(range(1, len(kinds) + 1))
    assert len(a.frames(template="ColoredProgressBarTemplate")) == n_kinds
    assert len(a.frames(template="ButtonFrameTemplate")) == 1
    total = len(a.g._MOCK_FRAMES)
    for _ in range(5):
        a.g.Ironledger_Walk.Refresh()
    counts = []
    for _ in range(3):
        a.run_slash("/walk")
        counts.append(a.active_ticker_count())
    assert counts == [base_tickers - 1, base_tickers, base_tickers - 1]
    a.run_slash("/walk")
    assert len(a.g._MOCK_FRAMES) == total
    assert len(a.frames(template="ColoredProgressBarTemplate")) == n_kinds


# ══════════════════════════════════════════════════════════════════════════════
# D1: the window is a ButtonFrameTemplate
# ══════════════════════════════════════════════════════════════════════════════
def test_window_is_a_button_frame_template_338_wide_titled_with_no_duplicate_heading():
    """[RED] template, width, title via the template's title bar, no button bar."""
    a = cw()
    f = a.g.Ironledger_WalkFrame
    assert f._template == "ButtonFrameTemplate"
    assert f._template != "BasicFrameTemplateWithInset"
    assert f.GetWidth(f) == 338
    title = f.TitleContainer.TitleText
    assert text(title) == "Ironledger Walk"
    assert a.same(a.g.Ironledger_WalkFrameTitleText, title)
    assert f._buttonBarHidden is True
    headings = [fs for fs in a.frames(kind="FontString") if fs._text == "Ironledger Walk"]
    assert len(headings) == 1


def test_portrait_is_the_minimap_icon_set_exactly_once():
    """[RED] the window's portrait and the minimap button's icon are the same art."""
    a = cw()
    f = window(a)
    assert f._portraitAsset == ICON
    calls = f._portraitAssetCalls
    assert [calls[i] for i in range(1, len(calls) + 1)] == [ICON]
    assert a.g.Ironledger_WalkMinimapButtonIcon._texturePath == ICON


def test_no_addon_made_close_button_and_the_template_one_hides_the_window_and_stops_the_ticker():
    """[RED] the corner close button is the template's; no bottom Close button."""
    a = cw()
    f = window(a)
    base = a.active_ticker_count()
    a.run_slash("/walk")
    assert window_shown(a) and a.active_ticker_count() == base + 1
    close = f.CloseButton
    assert a.same(close.GetParent(close), f)
    close.Click(close)
    assert not window_shown(a)
    assert a.active_ticker_count() == base
    a.run_slash("/walk")
    assert a.active_ticker_count() == base + 1
    assert "Close" not in [text(b) for b in a.frames(kind="Button")]


def test_every_row_widget_and_the_terminal_section_sit_in_the_inset():
    """[RED] D2: the inset is every row widget's parent; nothing addon-made hangs off the frame."""
    a = boot()
    with_steps(a)
    ins = inset(a)
    fields = ("title", "stateText", "alreadyText", "storedText", "elapsedText", "etaText",
              "bar", "start", "pause", "stop")
    kinds = a.g.Ironledger_Walk.kinds
    for i in range(1, len(kinds) + 1):
        ui = row(a, kinds[i].id)
        for field in fields + (("skipsText",) if ui.skipsText is not None else ()):
            w = ui[field]
            assert w is not None, (kinds[i].id, field)
            assert a.same(w.GetParent(w), ins), (kinds[i].id, field)
    assert row(a, "legacy_challenges").skipsText is None
    assert row(a, "item_tooltips").skipsText is not None
    others = [fontstring_starting(a, p) for p in
              ("Run in terminal", "All that are not current:", "Never step", "Older step",
               "Fresh step")]
    boxes = edit_boxes(a)
    assert len(boxes) == 3
    for w in others + boxes:
        assert a.same(w.GetParent(w), ins), text(w)


def test_row_texts_and_order_are_unchanged_by_the_move():
    """[GUARD] every row keeps its title, state, counts and buttons, top to bottom."""
    a = boot()
    refresh(a)
    texts = all_texts(a)
    assert any(t.startswith("Elapsed: ") for t in texts)
    assert any(t.startswith("Time left: ") for t in texts)
    ids = ["item_tooltips"] + NATIVE
    ys = {}
    for k in ids:
        ui = row(a, k)
        assert text(ui.title)
        assert text(ui.start) == "Start" and text(ui.pause) == "Pause" and text(ui.stop) == "Stop"
        chain = [point(ui[f])[2] for f in ("title", "stateText", "elapsedText", "etaText", "start")]
        assert chain == sorted(chain, reverse=True), k
        assert chain[0] > chain[1] > chain[2] and chain[3] > chain[4], k
        ys[k] = (chain[0], chain[-1])
    for prev, nxt in zip(ids, ids[1:]):
        assert ys[nxt][0] < ys[prev][1], (prev, nxt)


def test_window_height_grows_with_each_row_and_covers_the_last_widget():
    """[GUARD] the frame is as tall as its content needs."""
    a = cw()
    f = a.g.Ironledger_WalkFrame
    heights = [f.GetHeight(f)]
    for i in range(3):
        foreign(a, "grow%d" % i, state="idle")
        heights.append(f.GetHeight(f))
    assert heights == sorted(set(heights))
    last = row(a, "grow2").stop
    assert -point(last)[2] <= f.GetHeight(f)


def test_window_height_covers_the_terminal_section():
    """[GUARD] more host steps never make the window shorter, and it reaches the last box."""
    few = booted(steps=ALL_CURRENT_STEPS)
    many = booted()
    hf, hm = few.g.Ironledger_WalkFrame.GetHeight(few.g.Ironledger_WalkFrame), \
        many.g.Ironledger_WalkFrame.GetHeight(many.g.Ironledger_WalkFrame)
    assert hm >= hf > 0
    lowest = min(point(b)[2] for b in edit_boxes(many))
    assert hm >= -lowest


def test_window_position_drag_and_slash_are_unchanged_on_the_new_frame():
    """[GUARD] 0377 D1/D6: movable by left drag, position saved, /walk toggles."""
    a = cw()
    f = a.g.Ironledger_WalkFrame
    assert f.IsMovable(f) is True
    drag = f._dragButtons
    assert [drag[i] for i in range(1, len(drag) + 1)] == ["LeftButton"]
    a.run_script(f, "OnDragStart")
    assert f._moveStarts == 1
    a.run_script(f, "OnDragStop")
    saved = a.ironledger_walk_db()["window"]
    assert saved
    b = cw(saved_vars=a.saved_vars())
    g = b.g.Ironledger_WalkFrame
    p, _rel, rp, x, y = g.GetPoint(g, 1)
    assert (p, rp, x, y) == (saved["point"], saved["relativePoint"], saved["x"], saved["y"])


@pytest.mark.parametrize("junk", [{}, "junk"])
def test_a_junk_saved_position_falls_back_to_the_screen_centre(junk):
    """[GUARD] 0377 D1."""
    a = cw(saved_vars={"Ironledger_WalkDB": {"window": junk}})
    f = a.g.Ironledger_WalkFrame
    p, rel, rp, x, y = f.GetPoint(f, 1)
    assert (p, rp, x, y) == ("CENTER", "CENTER", 0, 0)
    assert a.same(rel, a.g.UIParent)


# ══════════════════════════════════════════════════════════════════════════════
# D4: the input border on a command box
# ══════════════════════════════════════════════════════════════════════════════
def test_each_command_box_wears_exactly_nine_distinct_input_border_pieces_and_stays_an_editbox():
    """[RED] the nine pieces are the box's own textures; the box is not InputScrollFrameTemplate."""
    a = booted()
    boxes = edit_boxes(a)
    assert len(boxes) == 3
    for b in boxes:
        assert b._kind == "EditBox"
        assert sorted(a.texture_paths(b)) == BORDER_PIECES
    every = [t for b in boxes for t in a.textures(b)]
    assert len(every) == 27
    for i, t in enumerate(every):
        for other in every[i + 1:]:
            assert not a.same(t, other)
    assert a.frames(template="InputScrollFrameTemplate") == []
    assert a.frames(kind="ScrollFrame") == []
    assert len([t for t in a.frames(kind="Texture") if BORDER in (t._texturePath or "")]) == 27


def test_a_current_step_gets_no_box_and_no_border():
    """[RED] borders follow boxes: one box (the runner), nine pieces."""
    a = booted(steps=ALL_CURRENT_STEPS)
    boxes = edit_boxes(a)
    assert len(boxes) == 1
    assert len([t for t in a.frames(kind="Texture") if BORDER in (t._texturePath or "")]) == 9
    b = booted(steps=ALL_CURRENT_STEPS, all_line="")
    assert edit_boxes(b) == []
    assert [t for t in b.frames(kind="Texture") if BORDER in (t._texturePath or "")] == []


def test_without_command_boxes_there_are_no_border_textures():
    """[GUARD] no host steps, or steps for another product: not a single input border piece."""
    a = boot()
    assert [t for t in a.frames(kind="Texture") if BORDER in (t._texturePath or "")] == []
    lua(a, 'Ironledger_WalkHostSteps = { ["wow_unlisted"] = { steps = { { id = "a", title = "T", '
           'command = "c" } } } }; Ironledger_Walk.buildHostSteps()')
    assert edit_boxes(a) == []
    assert [t for t in a.frames(kind="Texture") if BORDER in (t._texturePath or "")] == []
    assert "Run in terminal" not in all_texts(a)


def test_command_box_behaviour_is_unchanged_by_the_border():
    """[GUARD] 0441: a click selects it all, typing is undone, Ctrl+C releases focus."""
    a = booted()
    box = box_for(a, "run-a")
    a.editbox_click(box)
    assert selection(a, box) == (0, 5)
    a.editbox_user_edit(box, "junk")
    assert box._text == "run-a"
    assert selection(a, box) == (0, 5)
    a.editbox_key(box, "C", True)
    a.flush_timers()
    assert box._focused is False
    hide(a)
    show(a)
    assert not any(b._focused for b in edit_boxes(a))


def test_the_border_survives_use_and_status_refreshes():
    """[RED] nine pieces before and after a click, a Ctrl+C and two refreshes; none added."""
    a = booted()
    box = box_for(a, "run-a")
    before = a.texture_paths(box)
    assert sorted(before) == BORDER_PIECES
    a.editbox_click(box)
    a.editbox_key(box, "C", True)
    a.g.Ironledger_Walk.Refresh()
    a.g.Ironledger_Walk.Refresh()
    assert a.texture_paths(box) == before
    assert len(edit_boxes(a)) == 3


# ══════════════════════════════════════════════════════════════════════════════
# D5: the minimap button
# ══════════════════════════════════════════════════════════════════════════════
def test_minimap_button_template_ring_disc_and_named_icon():
    """[RED] MiniMapButtonTemplate, the tracking ring, the dark disc, the named icon."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    assert b._kind == "Button"
    assert b._template == "MiniMapButtonTemplate"
    paths = a.texture_paths(b)
    assert paths.count(RING) == 1 and paths.count(DISC) == 1
    assert paths.count(ICON) == 1
    icon = a.g.Ironledger_WalkMinimapButtonIcon
    assert icon._kind == "Texture" and a.same(icon.GetParent(icon), b)
    assert icon.GetTexture(icon) == ICON
    assert (b.GetWidth(b), b.GetHeight(b)) == (31, 31)


def test_minimap_press_runs_the_templates_nudge_and_the_addon_did_not_override_it():
    """[RED] OnMouseDown / OnMouseUp are the template's, moving the named icon."""
    a = cw()
    b = a.g.Ironledger_WalkMinimapButton
    assert b._template == "MiniMapButtonTemplate"
    icon = a.g.Ironledger_WalkMinimapButtonIcon
    a.run_script(b, "OnMouseDown")
    assert icon._nudged is True
    a.run_script(b, "OnMouseUp")
    assert icon._nudged is False


@pytest.mark.parametrize("angle,expected", [(45, 45), ("bad", 225), (None, 225), (720, 720)])
def test_minimap_button_placement_survives_the_template_change(angle, expected):
    """[GUARD] 0377 D6: a saved angle places it on the ring, a bad one falls back to 225."""
    saved = {} if angle is None else {"minimapAngle": angle}
    a = cw(saved_vars={"Ironledger_WalkDB": saved})
    b = a.g.Ironledger_WalkMinimapButton
    _p, _r, _rp, x, y = b.GetPoint(b, 1)
    r = 80
    assert x == pytest.approx(math.cos(math.radians(expected)) * r, abs=1e-6)
    assert y == pytest.approx(math.sin(math.radians(expected)) * r, abs=1e-6)
    b.Click(b)
    assert window_shown(a)
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Ironledger Walk", "No walk running"]


# ══════════════════════════════════════════════════════════════════════════════
# Copy standards
# ══════════════════════════════════════════════════════════════════════════════
def test_window_copy_with_a_bar_shown_has_no_em_dash_no_internal_doc_refs_and_no_raw_values():
    """[RED] the bar label and the stored text are plain "N of M" and "Stored N"."""
    a = cw([100, 101])
    stage_item(a, 100)
    stage_item(a, 101, cached=False)
    item_click(a, "Start")
    flush(a, 3)
    a.g.Ironledger_Walk.Refresh()
    b = bar_of(a, "item_tooltips")
    label, stored = a.bar_label(b), text(stored_of(a, "item_tooltips"))
    assert re.fullmatch(r"\d+ of \d+", label or "")
    assert re.fullmatch(r"Stored \d+", stored or "")
    a.run_script(a.g.Ironledger_WalkMinimapButton, "OnEnter")
    shown_texts = all_texts(a) + a.tooltip_lines() + [label, stored]
    assert text(window(a).TitleContainer.TitleText) == "Ironledger Walk"
    for t in shown_texts:
        assert "—" not in t
        assert "ADR" not in t
        for bad in ("nil", "nan", "NaN", "inf"):
            assert bad not in t, (bad, t)
