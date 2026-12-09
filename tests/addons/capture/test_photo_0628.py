"""ADR 0628 -- a character is photographed in game, Lua addon side (red phase, ADR 0139).

Ratified interface (the red plan binds): a new addon file `Photo.lua`, listed once in the `.toc`
after `Ironledger_Capture.lua`; `SCHEMA_VERSION` 130 -> 131. `Ironledger_CapturePhotoButton` is a
Button parented to the client's `CharacterFrame` (created at login when that frame exists; no
button and no error when it does not), tooltip exactly "Take photos". A press lazily creates and
reuses `Ironledger_CapturePhotoOverlay` (FULLSCREEN_DIALOG, all points on UIParent, mouse enabled)
with `.Backdrop` (black texture), `.Scene` (a full-screen `Model` of the race's select scene, only
when `RACE_SCENES` has one, keyed by `UnitRace`'s third return) and `.Player` (a `PlayerModel` of
"player", centred). Head: a square of 0.6 x overlay height at one `HEAD_ZOOM` and `HEAD_PAN` (ADR 0634); body: 0.72*H wide
x H tall, H = 0.9 x overlay height, zoom 0. Sequence: click -> `Screenshot()` (head) ->
SCREENSHOT_SUCCEEDED appends the head row -> reframe -> `Screenshot()` (body) only once `time()` is
past the head's -> SCREENSHOT_SUCCEEDED appends the body row -> overlay hidden. A row is exactly
`{kind, press, ts, rect={x,y,w,h}}` in `c["photos"]`; `press` is the head call's `time()`, `ts` is
this call's `time()`, `rect` is the player's resolved rect over the overlay's, origin bottom-left.
FAILED, an overlay click, an unreadable or empty rect and a raising `Screenshot()` each end the
press without a row for the unanswered shot; a press during a press is ignored; a stray event is
inert; the addon makes no gameplay call and sets no CVar.

Tags: [RED] fails today because the feature is missing; [GUARD] passes today (nothing exists to
misbehave) and must stay green once the feature lands.
"""
from __future__ import annotations

import pytest

from tests.suite_defaults import REALM
from tests.wow_addon_harness import SCHEMA_VERSION, addon_dir, addon_files_from_toc, load_addon

SCENES = {1: 131948, 2: 132003, 3: 131940, 4: 131993, 5: 132035, 6: 132046, 7: 131940,
          8: 132003, 95: 8035354, 96: 8035354}
TOKENS = {1: "Human", 2: "Orc", 3: "Dwarf", 4: "NightElf", 5: "Scourge", 6: "Tauren",
          7: "Gnome", 8: "Troll", 95: "Skyborne", 96: "Skyborne"}
T0 = 5000
KEYS = {"kind", "press", "ts", "rect"}


def _boot(race_id=2, token="Orc", screen=(1920, 1080), frame=True, **kw):
    """A booted, logged-in Forever character of `race_id` on a `screen`, the client's
    CharacterFrame staged (unless `frame=False`), the clock at T0."""
    a = load_addon(client="forever", **kw)
    a.set_unit_race("player", token, race_id)
    a.set_screen_size(*screen)
    if frame:
        a.stage_character_frame()
    a.set_time(1000)
    a.login()
    a.fire("PLAYER_ENTERING_WORLD", True, False)
    a.flush_timers()
    a.set_time(T0)
    return a


def _now(a):
    return int(a.g.MOCK.now)


def _advance(a, dt=1):
    """The clock moves on `dt` seconds and the queued timers (a poll) run."""
    a.set_time(_now(a) + dt)
    a.flush_timers()


def _press(a):
    a.press_photo_button()


def _head_done(a):
    """Press, answer the head, let the clock move past it so the body shot is taken."""
    _press(a)
    a.screenshot_succeeded()
    _advance(a)


def _full_press(a):
    _head_done(a)
    a.screenshot_succeeded()


def _photos(a):
    raw = a.char().get("photos")
    if not isinstance(raw, dict):
        return raw
    return [raw[k] for k in sorted(raw)]


def _overlay(a):
    return a.g.Ironledger_CapturePhotoOverlay


def _down(a):
    """The overlay is not on screen (never made, or hidden)."""
    o = _overlay(a)
    return o is None or not o.IsShown(o)


def _is(a, x, y):
    return a.lua.eval("function(x, y) return rawequal(x, y) end")(x, y)


def _rect(row):
    return tuple(row["rect"][k] for k in ("x", "y", "w", "h"))


def _approx_rect(row, x, y, w, h):
    assert _rect(row) == pytest.approx((x, y, w, h), abs=1e-6)


def _head_expect(W, H):
    side = 0.6 * H
    return ((W - side) / 2 / W, 0.2, side / W, 0.6)


def _body_expect(W, H):
    bh = 0.9 * H
    bw = 0.72 * bh
    return ((W - bw) / 2 / W, 0.05, bw / W, 0.9)


# ── the file, the version, the button ───────────────────────────────────────────────
def test_photo_lua_is_in_the_toc_once_after_the_tracker_and_the_schema_is_131():
    """[RED] Photo.lua ships (listed exactly once, after Ironledger_Capture.lua) and the capture
    is version stamped 131."""
    names = [p.name for p in addon_files_from_toc()]
    assert names.count("Photo.lua") == 1
    assert (addon_dir() / "Photo.lua").exists()
    assert names.index("Photo.lua") > names.index("Ironledger_Capture.lua")
    a = _boot()
    assert SCHEMA_VERSION >= 131      # a floor: later ADRs move it on
    assert a.db()["v"] == SCHEMA_VERSION


def test_the_camera_button_is_a_button_on_the_character_window():
    """[RED] A Button named Ironledger_CapturePhotoButton, child of CharacterFrame, with an OnClick."""
    a = _boot()
    b = a.g.Ironledger_CapturePhotoButton
    assert b is not None and b._kind == "Button", "no Ironledger_CapturePhotoButton"
    assert b.GetName(b) == "Ironledger_CapturePhotoButton"
    assert _is(a, b.GetParent(b), a.g.CharacterFrame)
    assert b._scripts["OnClick"] is not None


@pytest.mark.parametrize("close_level", [510, 37])
def test_the_button_draws_at_the_close_buttons_level(close_level):
    """[RED] The window's border art draws over its plain children (measured in game: the button at
    level 2 under a NineSlice at 500); the button takes its close button's level, whatever it is."""
    a = load_addon(client="forever")
    a.stage_character_frame(close_level=close_level)
    a.set_time(1000)
    a.login()
    a.fire("PLAYER_ENTERING_WORLD", True, False)
    a.flush_timers()
    b = a.g.Ironledger_CapturePhotoButton
    assert b is not None
    assert b.GetFrameLevel(b) == close_level


def test_hovering_the_button_says_take_photos_and_leaving_hides_it():
    """[RED] OnEnter: SetOwner, exactly one line "Take photos", shown; OnLeave hides it."""
    a = _boot()
    b = a.g.Ironledger_CapturePhotoButton
    assert b is not None and b._kind == "Button", "no Ironledger_CapturePhotoButton"
    tip = a.g.GameTooltip
    a.run_script(b, "OnEnter")
    assert a.tooltip_lines() == ["Take photos"]
    assert tip._owner is not None
    assert tip._shown is True
    a.run_script(b, "OnLeave")
    assert tip._shown is False


def test_no_character_frame_means_no_button_and_capture_still_runs():
    """[GUARD] A client without CharacterFrame (Era) boots with no button, no error, and the
    character is still captured."""
    a = _boot(frame=False)
    assert a.g.Ironledger_CapturePhotoButton is None
    assert a.g.CharacterFrame is None
    assert a.char().get("race_id") == 2
    assert _overlay(a) is None


def test_nothing_photographs_without_a_press():
    """[GUARD] Login, gear and model events, timers and a logout take no photo, write no row,
    draw no overlay, and the addon ships no key binding."""
    a = _boot()
    a.fire("PLAYER_EQUIPMENT_CHANGED", 1, False)
    a.fire("UNIT_MODEL_CHANGED", "player")
    a.flush_timers()
    a.logout()
    assert a.screenshots() == []
    assert _photos(a) in (None, [])
    assert _down(a)
    assert not (addon_dir() / "Bindings.xml").exists()


# ── the overlay and the two framings ────────────────────────────────────────────────
def test_a_press_covers_the_screen_with_a_black_full_screen_dialog():
    """[RED] The overlay is shown at FULLSCREEN_DIALOG over the whole screen, mouse enabled,
    with a full-screen black Backdrop; the head shot is taken."""
    a = _boot()
    _press(a)
    o = _overlay(a)
    assert o is not None, "no overlay after a press"
    assert o.IsShown(o) is True
    assert o.GetFrameStrata(o) == "FULLSCREEN_DIALOG"
    assert tuple(o.GetRect(o)) == (0, 0, 1920, 1080)
    assert o._mouse is True
    assert tuple(o.Backdrop._colorTexture[i] for i in (1, 2, 3, 4)) == (0, 0, 0, 1)
    assert tuple(o.Backdrop.GetRect(o.Backdrop)) == (0, 0, 1920, 1080)
    assert len(a.screenshots()) == 1


def test_the_head_is_a_centred_square_at_point_six_of_the_screen_height():
    """[RED] At the head's Screenshot(): overlay shown, ONE shown PlayerModel of "player",
    648 x 648 on 1920 x 1080, centred, 0 < zoom <= 1, the call time recorded."""
    a = _boot()
    _press(a)
    snap = a.screenshots()[0]
    assert snap["overlay_shown"] is True
    assert snap["unit"] == "player"
    assert snap["width"] == pytest.approx(648)
    assert snap["height"] == pytest.approx(648)
    assert 0 < snap["zoom"] <= 1
    assert snap["player_rect"] == pytest.approx((636, 216, 648, 648))
    assert snap["shown_player_models"] == 1
    assert snap["time"] == T0


def test_the_body_is_point_seven_two_wide_by_ninety_percent_tall_at_zoom_zero():
    """[RED] At the body's Screenshot(): ONE shown PlayerModel, 699.84 x 972 on 1920 x 1080,
    centred, zoom exactly 0."""
    a = _boot()
    _head_done(a)
    snap = a.screenshots()[1]
    assert snap["overlay_shown"] is True
    assert snap["unit"] == "player"
    assert snap["height"] == pytest.approx(972)
    assert snap["width"] == pytest.approx(699.84)
    assert snap["zoom"] == 0
    assert snap["player_rect"] == pytest.approx((610.08, 54, 699.84, 972))
    assert snap["shown_player_models"] == 1


def test_the_head_row_carries_the_call_time_and_the_resolved_rect():
    """[RED] SCREENSHOT_SUCCEEDED for the head writes one head row: ts and press are the
    Screenshot() call's time (not the answer's), the rect is the resolved fractions."""
    a = _boot()
    _press(a)
    a.set_time(T0 + 3)
    a.screenshot_succeeded()
    rows = _photos(a)
    assert len(rows) == 1
    assert rows[0]["kind"] == "head"
    assert rows[0]["ts"] == T0
    assert rows[0]["press"] == T0
    _approx_rect(rows[0], 0.33125, 0.2, 0.3375, 0.6)


def test_the_body_waits_for_the_clock_to_pass_the_heads_second():
    """[RED] A body shot in the head's second would share its file name: it is not taken
    until time() is past the head's, however often the timers run."""
    a = _boot()
    _press(a)
    a.screenshot_succeeded()
    a.flush_timers()
    assert len(a.screenshots()) == 1
    _advance(a)
    assert len(a.screenshots()) == 2
    assert a.screenshots()[1]["time"] == T0 + 1


def test_the_body_row_carries_the_head_presss_stamp_and_its_own_call_time():
    """[RED] The body row: kind body, press = the head call's time, ts = the body call's time,
    the body's resolved rect."""
    a = _boot()
    _full_press(a)
    rows = _photos(a)
    assert [r["kind"] for r in rows] == ["head", "body"]
    assert rows[1]["press"] == T0
    assert rows[1]["ts"] == T0 + 1
    _approx_rect(rows[1], 0.31775, 0.05, 0.3645, 0.9)


def test_a_row_is_exactly_kind_press_ts_and_rect_of_fractions():
    """[RED] Exactly the four keys, a rect of exactly x y w h, every fraction in (0, 1], integer
    times, and one press stamp on both rows."""
    a = _boot()
    _full_press(a)
    rows = _photos(a)
    assert len(rows) == 2
    for r in rows:
        assert set(r) == KEYS
        assert set(r["rect"]) == {"x", "y", "w", "h"}
        assert all(isinstance(v, (int, float)) and 0 < v <= 1 for v in r["rect"].values())
        assert float(r["ts"]).is_integer() and float(r["press"]).is_integer()
    assert rows[0]["press"] == rows[1]["press"]


@pytest.mark.parametrize("screen", [(1000, 500), (2560, 1080), (1000, 1000)])
def test_the_framing_follows_the_overlay_not_a_fixed_resolution(screen):
    """[RED] The shapes derive from the overlay's height and the rect is a fraction of the
    overlay's own rect, so a differently shaped screen scales."""
    W, H = screen
    a = _boot(screen=screen)
    _full_press(a)
    shots = a.screenshots()
    assert shots[0]["width"] == pytest.approx(0.6 * H)
    assert shots[0]["height"] == pytest.approx(0.6 * H)
    assert shots[1]["height"] == pytest.approx(0.9 * H)
    assert shots[1]["width"] == pytest.approx(0.72 * 0.9 * H)
    rows = _photos(a)
    _approx_rect(rows[0], *_head_expect(W, H))
    _approx_rect(rows[1], *_body_expect(W, H))


def test_the_rect_is_read_from_the_resolved_frame_not_recomputed():
    """[RED] The player's rect forced to (100, 200, 500, 500) over a 1000 x 1000 overlay is
    recorded as {0.1, 0.2, 0.5, 0.5}."""
    a = _boot(screen=(1000, 1000))
    a.force_rect("PlayerModel", 100, 200, 500, 500)
    _press(a)
    a.screenshot_succeeded()
    rows = _photos(a)
    assert rows is not None and len(rows) == 1
    _approx_rect(rows[0], 0.1, 0.2, 0.5, 0.5)


def test_the_head_zoom_is_one_constant_for_every_race_and_the_body_is_zero():
    """[RED] 0 < head zoom <= 1, equal across races; body zoom exactly 0."""
    zooms = {}
    for rid in (2, 6, 1):
        a = _boot(race_id=rid, token=TOKENS[rid])
        _head_done(a)
        zooms[rid] = (a.screenshots()[0]["zoom"], a.screenshots()[1]["zoom"])
    heads = {z[0] for z in zooms.values()}
    assert len(heads) == 1 and 0 < heads.pop() <= 1
    assert all(z[1] == 0 for z in zooms.values())


# ── a whole press, and a second ─────────────────────────────────────────────────────
def test_a_complete_press_has_a_head_then_a_body_and_removes_the_overlay():
    """[RED] Two rows in order, two shots, no third, the overlay hidden, nothing shown."""
    a = _boot()
    _full_press(a)
    assert [r["kind"] for r in _photos(a)] == ["head", "body"]
    assert len(a.screenshots()) == 2
    assert _down(a)
    _advance(a, 5)
    assert len(a.screenshots()) == 2


def test_the_overlay_is_made_once_and_reused():
    """[RED] A second press shows the same frame: one CreateFrame for its name."""
    a = _boot()
    _full_press(a)
    _advance(a)
    _full_press(a)
    assert a.frame_count_by_name("Ironledger_CapturePhotoOverlay") == 1


def test_rows_are_appended_across_presses_and_never_replaced():
    """[RED] Press 1 at 7000, press 2 at 9000: four rows, the first two unchanged."""
    a = _boot()
    a.set_time(7000)
    _full_press(a)
    first = _photos(a)
    a.set_time(9000)
    _full_press(a)
    rows = _photos(a)
    assert [r["kind"] for r in rows] == ["head", "body", "head", "body"]
    assert [r["press"] for r in rows] == [7000, 7000, 9000, 9000]
    assert [r["ts"] for r in rows] == [7000, 7001, 9000, 9001]
    assert rows[:2] == first


def test_a_press_after_a_completed_press_works_again():
    """[RED] The press returns to idle: a fresh click takes another head shot."""
    a = _boot()
    _full_press(a)
    _advance(a)
    _press(a)
    assert len(a.screenshots()) == 3
    assert not _down(a)


def test_the_photos_key_is_absent_until_the_first_success():
    """[RED] A login writes none, and a press whose shot fails still writes none (no {} either)."""
    a = _boot()
    assert a.char().get("photos") is None
    _press(a)
    assert len(a.screenshots()) == 1, "the press took no shot"
    a.screenshot_failed()
    assert a.char().get("photos") is None


def test_a_pre_existing_ledger_is_kept_whole_and_appended_to():
    """[RED] 600 rows already stored stay byte for byte, and a press adds two (no pruning)."""
    a = _boot()
    old = [{"kind": "head" if i % 2 else "body", "press": i, "ts": i,
            "rect": {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}} for i in range(1, 601)]
    a.g.Ironledger_CaptureDB["chars"][f"{REALM}.Bob"]["photos"] = a._py_to_lua(old)
    _full_press(a)
    rows = _photos(a)
    assert len(rows) == 602
    assert rows[:600] == old
    assert [r["kind"] for r in rows[600:]] == ["head", "body"]


def test_a_non_table_photos_value_is_replaced_by_a_fresh_array():
    """[RED] A hand-edited string where the ledger belongs raises nothing; the press writes
    its two rows into a fresh array."""
    a = _boot()
    a.g.Ironledger_CaptureDB["chars"][f"{REALM}.Bob"]["photos"] = "junk"
    _full_press(a)
    assert [r["kind"] for r in _photos(a)] == ["head", "body"]


def test_the_ledger_survives_other_captures_and_a_logout():
    """[RED] A level-up refresh and the logout flush rebuild the entry's other sections and leave
    the two rows and the race id alone."""
    a = _boot()
    _full_press(a)
    before = _photos(a)
    a.level_up(22)
    a.logout()
    assert _photos(a) == before
    assert len(before) == 2
    assert a.char()["race_id"] == 2


def test_a_press_writes_only_the_photos_section():
    """[RED] No other ledger or section is touched by a press."""
    a = _boot()
    before = a.char()
    _full_press(a)
    after = a.char()
    assert "photos" in after
    for k, v in after.items():
        if k != "photos" and isinstance(v, (dict, list)):
            assert v == before.get(k), k


def test_the_photos_serialise_into_the_saved_file(tmp_path):
    """[RED] The saved file parses back with the same two rows (numbers and strings only)."""
    from ironledger.ingest.capture.savedvars import parse_file

    a = _boot()
    _full_press(a)
    p = tmp_path / "Ironledger_Capture.lua"
    p.write_text(a.saved_variables_text())
    _, chars = parse_file(p)
    rows = chars[f"{REALM}.Bob"]["photos"]
    rows = [rows[k] for k in sorted(rows)] if isinstance(rows, dict) else rows
    assert [r["kind"] for r in rows] == ["head", "body"]
    assert rows[0]["ts"] == T0


# ── the backdrop ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("race_id,scene", sorted(SCENES.items()))
def test_the_backdrop_is_the_races_select_scene_behind_the_player(race_id, scene):
    """[RED] A full-screen Model of the race id's scene, created before the player model (so it
    draws behind it); the black backdrop is always there; the lookup is by id (the token is the
    same "Skyborne" for 95 and 96, and Dwarf/Gnome, Orc/Troll share a file)."""
    a = _boot(race_id=race_id, token=TOKENS[race_id])
    _press(a)
    snaps = a.screenshots()
    assert snaps, "no shot taken"
    snap = snaps[0]
    assert snap["has_scene"] is True
    assert snap["scene_file"] == scene
    assert snap["scene_rect"] == pytest.approx((0, 0, 1920, 1080))
    assert snap["backdrop_color"] == (0, 0, 0, 1)
    assert snap["shown_scene_models"] == 1
    assert a.set_model_calls() == [scene]
    o = _overlay(a)
    assert o.Scene._kind == "Model"
    frames = a.g._MOCK_FRAMES
    order = [frames[i] for i in range(1, len(frames) + 1)]
    ids = [str(f) for f in order]
    assert ids.index(str(o.Scene)) < ids.index(str(o.Player))


def test_the_backdrop_follows_the_race_id_never_the_token():
    """[RED] A token that says Orc with Tauren's id draws the Tauren scene; a missing token with
    Orc's id draws the Orc scene."""
    a = _boot(race_id=6, token="Orc")
    _press(a)
    assert a.screenshots()[0]["scene_file"] == 132046
    b = _boot(race_id=2, token=None)
    _press(b)
    assert b.screenshots()[0]["scene_file"] == 132003


@pytest.mark.parametrize("race_id", [0, 9, 10, 94, 97, 999999, -1, None])
def test_a_race_with_no_scene_gets_the_plain_black_backdrop_and_still_photographs(race_id):
    """[RED] No Model scene is shown or ever given SetModel; the black texture is there; the
    press still writes its two rows."""
    a = _boot(race_id=race_id, token="Foo")
    _full_press(a)
    snaps = a.screenshots()
    assert len(snaps) == 2
    assert snaps[0]["has_scene"] is False
    assert snaps[0]["shown_scene_models"] == 0
    assert snaps[0]["backdrop_color"] == (0, 0, 0, 1)
    assert a.set_model_calls() == []
    assert [r["kind"] for r in _photos(a)] == ["head", "body"]


# ── failures and the press that can always be ended ─────────────────────────────────
def test_a_failed_head_writes_nothing_and_ends_the_press():
    """[RED] No row, no body shot, the overlay down; a late SUCCEEDED writes nothing; the next
    press starts normally."""
    a = _boot()
    _press(a)
    assert len(a.screenshots()) == 1
    a.screenshot_failed()
    assert _photos(a) in (None, [])
    assert len(a.screenshots()) == 1
    assert _down(a)
    _advance(a)
    a.screenshot_succeeded()
    assert _photos(a) in (None, [])
    assert len(a.screenshots()) == 1
    _press(a)
    assert len(a.screenshots()) == 2
    assert not _down(a)


def test_a_failed_body_keeps_the_head_row_only():
    """[RED] The head row stays, there is no body row and no third shot, the overlay is down, a
    fresh press works."""
    a = _boot()
    _head_done(a)
    a.screenshot_failed()
    assert [r["kind"] for r in _photos(a)] == ["head"]
    assert len(a.screenshots()) == 2
    assert _down(a)
    _advance(a)
    _press(a)
    assert len(a.screenshots()) == 3


def test_a_press_during_a_press_is_ignored():
    """[RED] Extra clicks while the head and then the body are in flight take no shot and add
    no row; the press ends with exactly two rows."""
    a = _boot()
    _press(a)
    _press(a)
    _press(a)
    assert len(a.screenshots()) == 1
    a.screenshot_succeeded()
    _advance(a)
    assert len(a.screenshots()) == 2
    _press(a)
    assert len(a.screenshots()) == 2
    a.screenshot_succeeded()
    assert [r["kind"] for r in _photos(a)] == ["head", "body"]
    assert a.frame_count_by_name("Ironledger_CapturePhotoOverlay") == 1


def test_a_click_on_the_overlay_ends_the_press_and_a_late_answer_writes_nothing():
    """[RED] During the head: the overlay goes down at once, and the answer that arrives later
    writes no row and takes no body shot."""
    a = _boot()
    _press(a)
    a.click_photo_overlay()
    assert _down(a)
    a.screenshot_succeeded()
    _advance(a)
    assert _photos(a) in (None, [])
    assert len(a.screenshots()) == 1


def test_a_click_during_the_body_keeps_the_head_row_only():
    """[RED] Head answered, body in flight, click: the head row stays, the body's late answer
    writes nothing."""
    a = _boot()
    _head_done(a)
    a.click_photo_overlay()
    assert _down(a)
    a.screenshot_succeeded()
    assert [r["kind"] for r in _photos(a)] == ["head"]
    assert len(a.screenshots()) == 2


@pytest.mark.parametrize("how", ["overlay_nil", "player_nil", "overlay_empty", "player_empty"])
def test_an_unreadable_or_empty_rect_takes_no_shot_and_ends_the_press(how):
    """[RED] A nil or zero-size rect for the player or the overlay: no Screenshot(), no row,
    the overlay down, and the press is over (a later press, rects restored, shoots)."""
    a = _boot()
    key = "Ironledger_CapturePhotoOverlay" if how.startswith("overlay") else "PlayerModel"
    if how.endswith("nil"):
        a.force_rect_nil(key)
    else:
        a.force_rect(key, 0, 0, 0, 0)
    _press(a)
    assert a.g.Ironledger_CapturePhotoButton is not None, "no button"
    assert a.screenshots() == []
    assert _photos(a) in (None, [])
    assert _down(a)
    a.clear_forced_rect(key)
    _press(a)
    assert len(a.screenshots()) == 1


def test_a_rect_that_goes_unreadable_before_the_body_ends_the_press_with_the_head_kept():
    """[RED] The body shot is not taken when the player's rect can no longer be read."""
    a = _boot()
    _press(a)
    a.screenshot_succeeded()
    a.force_rect_nil("PlayerModel")
    _advance(a)
    assert len(a.screenshots()) == 1
    assert [r["kind"] for r in _photos(a)] == ["head"]
    assert _down(a)


def test_stray_screenshot_events_with_no_press_are_inert():
    """[GUARD] The operator's own screenshots fire the same events: with no press in flight, and
    after a finished or failed press, they write no row and take no shot."""
    a = _boot()
    a.screenshot_succeeded()
    a.screenshot_failed()
    assert a.char().get("photos") is None
    assert a.screenshots() == []


def test_a_stray_success_after_a_finished_press_adds_nothing():
    """[RED] Two rows and two shots stand after an extra SUCCEEDED."""
    a = _boot()
    _full_press(a)
    assert len(_photos(a)) == 2
    a.screenshot_succeeded()
    _advance(a)
    assert len(_photos(a)) == 2
    assert len(a.screenshots()) == 2


def test_a_duplicate_success_writes_one_row_and_triggers_one_next_shot():
    """[RED] SUCCEEDED twice for the head in one second: one head row, then exactly one body
    shot once the clock moves; the body's own duplicate adds no third row."""
    a = _boot()
    _press(a)
    a.fire("SCREENSHOT_SUCCEEDED")
    a.fire("SCREENSHOT_SUCCEEDED")
    assert [r["kind"] for r in _photos(a)] == ["head"]
    assert len(a.screenshots()) == 1
    _advance(a)
    assert len(a.screenshots()) == 2
    a.fire("SCREENSHOT_SUCCEEDED")
    a.fire("SCREENSHOT_SUCCEEDED")
    assert [r["kind"] for r in _photos(a)] == ["head", "body"]
    assert len(a.screenshots()) == 2


def test_a_body_call_time_is_when_it_is_taken_not_when_the_head_answered_or_the_body_does():
    """[RED] Head called at 5000, answered at 5007: the body waits out that second (ADR 0632
    D1), is called at 5008, and its row is stamped 5008 though its answer comes at 5015."""
    a = _boot()
    _press(a)
    a.set_time(T0 + 7)
    a.screenshot_succeeded()
    _advance(a)
    assert a.screenshots()[1]["time"] == T0 + 8
    a.set_time(T0 + 15)
    a.screenshot_succeeded()
    rows = _photos(a)
    assert [(r["kind"], r["press"], r["ts"]) for r in rows] == [
        ("head", T0, T0), ("body", T0, T0 + 8)]


def test_a_logout_mid_press_writes_nothing_further():
    """[RED] The answer that arrives after PLAYER_LOGOUT writes no row."""
    a = _boot()
    _press(a)
    assert len(a.screenshots()) == 1
    a.logout()
    a.screenshot_succeeded()
    _advance(a)
    assert _photos(a) in (None, [])
    assert len(a.screenshots()) == 1


def test_a_character_whose_identity_is_unreadable_takes_no_shot():
    """[RED] With the player's name unreadable (the addon's entry() guard) a press takes no shot
    and writes no row."""
    a = _boot()
    a.g.MOCK.units["player"].nameSecret = True
    _press(a)
    assert a.screenshots() == []
    assert _down(a)


def test_a_screenshot_that_raises_ends_the_press_instead_of_sticking_it():
    """[RED] A raising Screenshot(): nothing escapes the click, the overlay goes down, no row; the
    next press (call restored) is not ignored and its head answers into a row."""
    a = _boot()
    a.set_screenshot_raises("boom")
    _press(a)
    assert a.g.Ironledger_CapturePhotoOverlay is not None, "the press never ran"
    assert _down(a)
    assert _photos(a) in (None, [])
    a.set_screenshot_raises(None)
    _press(a)
    assert len(a.screenshots()) == 1
    a.screenshot_succeeded()
    assert [r["kind"] for r in _photos(a)] == ["head"]


# ── the standing rules ──────────────────────────────────────────────────────────────
def test_the_press_makes_no_gameplay_call_and_sets_no_cvar():
    """[RED] A whole press and a failed press touch display and Screenshot() only."""
    a = _boot()
    _full_press(a)
    _advance(a)
    _press(a)
    a.screenshot_failed()
    assert len(a.screenshots()) == 3
    assert a.gameplay_calls() == []
    assert a.set_cvar_calls() == []


def test_the_body_waits_for_the_clock_to_pass_the_second_the_head_was_answered():
    """[RED] ADR 0632 D1: the client names a screenshot when it writes it, and answers once it
    has. A head called at T0 and answered at T0+1 has its file stamped up to T0+1, so the body
    is not called until time() is past T0+1; its row's ts is that later call's time."""
    a = _boot()
    _press(a)
    a.set_time(T0 + 1)
    a.screenshot_succeeded()
    a.flush_timers()
    assert len(a.screenshots()) == 1
    _advance(a)
    assert len(a.screenshots()) == 2
    assert a.screenshots()[1]["time"] == T0 + 2
    a.screenshot_succeeded()
    rows = _photos(a)
    assert [(r["kind"], r["press"], r["ts"]) for r in rows] == [("head", T0, T0), ("body", T0, T0 + 2)]


def test_the_head_is_framed_tight_on_the_face():
    """[RED] ADR 0634 D2: zoom 0.85, the view panned down 0.3 of the head square."""
    a = _boot()
    _press(a)
    snap = a.screenshots()[0]
    assert snap["zoom"] == pytest.approx(0.85)
    assert _seq(snap["view"]) == pytest.approx([0, -0.3 * 648])


@pytest.mark.parametrize("screen", [(1000, 500), (2560, 1440)])
def test_the_head_pan_follows_the_square(screen):
    """[RED] ADR 0634 D2: the pan is a share of the square, not a fixed distance."""
    a = _boot(screen=screen)
    _press(a)
    assert _seq(a.screenshots()[0]["view"]) == pytest.approx([0, -0.3 * 0.6 * screen[1]])


def test_the_body_is_not_panned():
    """[RED] ADR 0634: the full body keeps the unpanned zoom-0 view."""
    a = _boot()
    _full_press(a)
    snap = a.screenshots()[1]
    assert snap["zoom"] == 0
    assert _seq(snap["view"]) == [0, 0]


# -- the headshot is drawn on the Dressing Room's painting (ADR 0633) ---------------------------

PAINTING = "Interface\\DressUpFrame\\DressUpBackground-"


def _painting(token):
    return [f"{PAINTING}{token}{n}" for n in (1, 2, 3, 4)]


def _seq(v):
    """A Lua array the harness hands back as a 1-based dict, as a list."""
    return [v[k] for k in sorted(v)] if isinstance(v, dict) else list(v)


def _tiles(snap):
    return _seq(snap["tiles"])


def _tile_geometry(side):
    """The four tiles laid out as the Dressing Room lays them (DressUpFrames.xml:324-349): the
    plate is the head square's width and 523/434 of it tall; left column 349/434 of the width,
    top row 348/523 of the height. Each tile: (w, h, x, y) from the plate's top-left."""
    w, h = side, side * 523 / 434
    lw, rw = w * 349 / 434, w * 85 / 434
    th, bh = h * 348 / 523, h * 175 / 523
    return [(lw, th, 0, 0), (rw, th, lw, 0), (lw, bh, 0, -th), (rw, bh, lw, -th)]


def test_the_head_is_shot_on_the_races_dressing_room_painting():
    """[RED] D1: the four DressUpBackground-<race token>1..4 tiles, in order, shown and loaded,
    on a plate as wide as the head square, aligned to the square's top, 523/434 as tall."""
    a = _boot()
    _press(a)
    snap = a.screenshots()[0]
    assert snap["plate_shown"] is True
    assert [t["path"] for t in _tiles(snap)] == _painting("Orc")
    assert all(t["shown"] and t["loaded"] for t in _tiles(snap))
    side = 648.0
    assert _seq(snap["plate_size"]) == pytest.approx([side, side * 523 / 434])
    assert _seq(snap["plate_point"]) == ["TOP", "TOP", 0, 0]
    assert snap["plate_on_player"] is True


def test_the_tiles_are_laid_out_as_the_dressing_room_lays_them():
    """[RED] D1: each tile's size and offset from the plate's top-left, on 1920 x 1080."""
    a = _boot()
    _press(a)
    snap = a.screenshots()[0]
    for tile, (w, h, x, y) in zip(_tiles(snap), _tile_geometry(648.0)):
        assert tile["point"] == "TOPLEFT"
        assert tile["on_plate"] is True
        assert (tile["w"], tile["h"], tile["x"], tile["y"]) == pytest.approx((w, h, x, y))


@pytest.mark.parametrize("screen", [(1000, 500), (2560, 1080)])
def test_the_plate_follows_the_head_square_on_any_screen(screen):
    """[RED] D1: the plate scales with the square (0.6 x the overlay height)."""
    a = _boot(screen=screen)
    _press(a)
    side = 0.6 * screen[1]
    assert _seq(a.screenshots()[0]["plate_size"]) == pytest.approx([side, side * 523 / 434])


def test_the_painting_is_read_by_the_races_own_token():
    """[RED] D1: the token is UnitRace's second return, as the Dressing Room reads it."""
    a = _boot(race_id=5, token="Scourge")
    _press(a)
    assert [t["path"] for t in _tiles(a.screenshots()[0])] == _painting("Scourge")


def test_the_plate_draws_between_the_scene_and_the_player():
    """[RED] D1: the scene behind the plate, the player in front of it."""
    a = _boot()
    _press(a)
    snap = a.screenshots()[0]
    assert snap["scene_level"] < snap["plate_level"] < snap["player_level"]


def test_the_plate_is_black_beneath_its_tiles():
    """[RED] D2: the plate is filled black under the painting."""
    a = _boot()
    _press(a)
    assert a.screenshots()[0]["plate_fill"] and _seq(a.screenshots()[0]["plate_fill"]) == [0, 0, 0, 1]


def test_a_race_without_a_painting_gets_a_plain_black_head():
    """[RED] D2: any of the four files missing -> no tile shows, the plate stays black, and the
    head is taken without waiting."""
    a = _boot()
    a.missing_texture(_painting("Orc")[2])
    _press(a)
    shots = a.screenshots()
    assert len(shots) == 1
    assert shots[0]["plate_shown"] is True
    assert not any(t["shown"] for t in _tiles(shots[0]))
    assert shots[0]["plate_fill"] and _seq(a.screenshots()[0]["plate_fill"]) == [0, 0, 0, 1]


def test_the_head_waits_for_the_painting_to_load():
    """[RED] D3: no head until all four tiles have loaded; then it is taken a frame later, at
    the time of that call."""
    a = _boot()
    a.defer_texture_loads()
    _press(a)
    a.flush_timers()
    a.flush_timers()
    assert a.screenshots() == []
    assert _overlay(a)._shown is True
    a.finish_texture_loads()
    a.flush_timers()          # this frame sees them loaded
    a.flush_timers()          # the next frame takes the head
    shots = a.screenshots()
    assert len(shots) == 1
    assert all(t["loaded"] for t in _tiles(shots[0]))
    assert shots[0]["time"] == T0


def test_a_click_while_the_painting_loads_ends_the_press():
    """[RED] D3 / 0628 D3a: the overlay click ends the press; the load arriving after takes no
    shot and writes no row."""
    a = _boot()
    a.defer_texture_loads()
    _press(a)
    a.click_photo_overlay()
    a.finish_texture_loads()
    for _ in range(3):
        a.flush_timers()
    assert a.screenshots() == []
    assert _overlay(a)._shown is False
    assert not _photos(a)


def test_the_head_does_not_wait_for_the_scene():
    """[RED] D4: the scene is for the body; a scene still loading does not hold the head."""
    a = _boot()
    a.defer_model_loads()
    _press(a)
    assert len(a.screenshots()) == 1


def test_the_body_is_shot_on_the_scene_without_the_plate():
    """[RED] D4: the body: plate hidden, the race's scene loaded behind the player."""
    a = _boot()
    _full_press(a)
    snap = a.screenshots()[1]
    assert snap["plate_shown"] is False
    assert snap["scene_file"] == SCENES[2]
    assert snap["scene_loaded"] is True


def test_the_body_waits_for_the_scene_to_load():
    """[RED] D4: past the head's answer second but the scene still loading: no body until its
    OnModelLoaded; then the body is taken at the next poll."""
    a = _boot()
    a.defer_model_loads()
    _press(a)
    a.screenshot_succeeded()
    _advance(a)
    _advance(a)
    assert len(a.screenshots()) == 1
    a.finish_model_loads()
    _advance(a, 0)
    shots = a.screenshots()
    assert len(shots) == 2
    assert shots[1]["scene_loaded"] is True


def test_a_second_scene_load_answer_takes_nothing_extra():
    """[RED] The scene's OnModelLoaded running again takes no further shot."""
    a = _boot()
    a.defer_model_loads()
    _press(a)
    a.finish_model_loads()
    a.g.MOCK_RUN_SCRIPT(_overlay(a).Scene, "OnModelLoaded")
    a.flush_timers()
    assert len(a.screenshots()) == 1


def test_a_race_with_no_scene_does_not_wait_for_a_load():
    """[GUARD] No scene (0628 D4: plain black): the body does not wait for a load."""
    a = _boot(race_id=99, token="Nobody")
    a.defer_model_loads()
    _full_press(a)
    assert len(a.screenshots()) == 2
    assert a.screenshots()[1]["has_scene"] is False


# -- each race's headshot is centred on its face (ADR 0638) ------------------------------------

@pytest.mark.parametrize("race_id, token, dx, dy", [
    (2, "Orc", 0, 0),
    (3, "Dwarf", 0, 0.05),
    (8, "Troll", 0, 0.10),
    (6, "Tauren", 0, 0.15),
    (5, "Scourge", 0, 0.15),
    (95, "Skyborne", -0.15, 0.10),
    (96, "Skyborne", -0.15, 0.10),
    (1, "Human", 0, 0),
    (4, "NightElf", 0, 0),
    (7, "Gnome", 0, 0),
    (99, "Nobody", 0, 0),
])
def test_each_race_is_shifted_onto_the_orcs_face_line(race_id, token, dx, dy):
    """[RED] D1-D3: the head's pan is 0634's (0, -0.3) of the square plus the race's shift, keyed
    by race id; an unmeasured race has none."""
    a = _boot(race_id=race_id, token=token)
    _press(a)
    assert _seq(a.screenshots()[0]["view"]) == pytest.approx([dx * 648, (-0.3 + dy) * 648])


def test_the_body_takes_no_race_shift():
    """[RED] D1: the shift is the head's; the full body stays unpanned."""
    a = _boot(race_id=95, token="Skyborne")
    _full_press(a)
    assert _seq(a.screenshots()[1]["view"]) == [0, 0]
