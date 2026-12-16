"""Host-side RED specs for ADR 0710 (Ironledger_ProbeKit lists the in-game tests still pending), authored by
red-phase (ADR 0139) from the synthesized plan. They drive the REAL, unmodified `addons/Ironledger_ProbeKit`
through the mock WoW client (`probekit_only` boot) and assert on the emitted `Ironledger_ProbeKitDB` rows and
the `Ironledger_ProbeKitTestsFrame` window.

[RED] tests fail until the listener narrows (D2) and `Tests.lua` / `Window.lua` exist (D3/D4);
[GUARD] tests pin behaviour that must stay unchanged and pass against today's Ironledger_ProbeKit.lua.
"""
from __future__ import annotations

from tests import REPO_ROOT

import re
from pathlib import Path

from tests.wow_addon_harness import load_addon

TOC = REPO_ROOT / "addons" / "Ironledger_ProbeKit" / "Ironledger_ProbeKit.toc"
KNOWN_CURRENCIES = [515, 1792, 3402, 3468, 3469, 3473, 3485, 3498, 3499]
STANDING = ["rank2800", "pvpLifetime", "pvpSession", "pvpYesterday", "pvpThisWeek", "pvpLastWeek"]
PVP_FIVE = STANDING[1:]


def boot(**kw):
    return load_addon(probekit_only=True, **kw)


def tags(a, start=0):
    return [r["tag"] for r in a.probekit_rows()[start:]]


def count(a):
    return len(a.probekit_rows())


def stage_rank(a, level):
    a.g.MOCK_SET_RANK_POINTS(a._py_to_lua({"renownLevel": level, "renownReputationEarned": 0}))


def standing_tags(why):
    return [f"{s}:{why}" for s in STANDING]


def frame(a):
    return a.g.Ironledger_ProbeKitTestsFrame


def shown(a):
    f = frame(a)
    return f is not None and bool(f.IsShown(f))


def text(w):
    return w.GetText(w)


def open_window(a):
    a.fire("PLAYER_ENTERING_WORLD", True, False)
    assert shown(a), "the Pending tests window was not shown"
    return frame(a)


def entry_texts(f):
    out = []
    for i in range(1, len(f.Entries) + 1):
        e = f.Entries[i]
        out.append((text(e.Heading), text(e.Who), text(e.Steps), text(e.Saves)))
    return out


# ---- listener (D2) -------------------------------------------------------------------------

def test_login_reads_everything_once():
    """[GUARD] PLAYER_LOGIN logs the event and reads hardcore, the six standing reads and every
    known currency, each tagged PLAYER_LOGIN."""
    a = boot()
    a.fire("PLAYER_LOGIN")
    got = tags(a)
    expect = (["event:PLAYER_LOGIN", "hardcore:PLAYER_LOGIN"] + standing_tags("PLAYER_LOGIN")
              + [f"currency:{i}:PLAYER_LOGIN" for i in KNOWN_CURRENCIES])
    assert sorted(got) == sorted(expect)


def test_entering_world_records_nothing():
    """[RED] PLAYER_ENTERING_WORLD (zone change or first login) adds no row and reads nothing."""
    a = boot()
    for args in ((False, False), (True, False)):
        a.fire("PLAYER_ENTERING_WORLD", *args)
    assert tags(a) == []


def test_currency_update_without_id_records_nothing():
    """[RED] CURRENCY_DISPLAY_UPDATE with no argument, and with an explicit nil, adds no row."""
    a = boot()
    a.fire("CURRENCY_DISPLAY_UPDATE")
    a.fire("CURRENCY_DISPLAY_UPDATE", None)
    a.advance(1)
    assert tags(a) == []


def test_currency_update_with_id_logs_and_reads():
    """[GUARD] CURRENCY_DISPLAY_UPDATE(1792, 50, 1): an event row carrying the id, the currency
    read now and the same read tagged +0.5s after half a second."""
    a = boot()
    a.fire("CURRENCY_DISPLAY_UPDATE", 1792, 50, 1)
    rows = a.probekit_rows()
    assert [r["tag"] for r in rows] == ["event:CURRENCY_DISPLAY_UPDATE",
                                        "currency:1792:CURRENCY_DISPLAY_UPDATE"]
    assert rows[0]["v"][1] == 1792
    a.advance(0.5)
    assert tags(a)[-1] == "currency:1792:CURRENCY_DISPLAY_UPDATE+0.5s"
    assert count(a) == 3


def test_secret_currency_id_records_nothing():
    """[RED] A secret first argument is neither logged nor read."""
    a = boot()
    a.fire("CURRENCY_DISPLAY_UPDATE", a.SECRET, 50, 1)
    a.advance(1)
    assert tags(a) == []


def test_honor_event_reads_standing_now_and_later():
    """[GUARD] CHAT_MSG_COMBAT_HONOR_GAIN: the event row and the six standing reads now, the six
    again tagged +0.5s after half a second."""
    a = boot()
    a.fire("CHAT_MSG_COMBAT_HONOR_GAIN", "Bob dies, honorable kill.")
    why = "CHAT_MSG_COMBAT_HONOR_GAIN"
    assert sorted(tags(a)) == sorted([f"event:{why}"] + standing_tags(why))
    a.advance(0.5)
    assert sorted(tags(a)[7:]) == sorted(standing_tags(why + "+0.5s"))


def test_regen_after_honor_event_reads_standing_once():
    """[RED] A honor event arms one standing read at the next PLAYER_REGEN_ENABLED; a second
    PLAYER_REGEN_ENABLED reads nothing, and no PLAYER_REGEN_ENABLED event row is ever logged."""
    a = boot()
    a.fire("CHAT_MSG_COMBAT_HONOR_GAIN", "x")
    a.fire("PLAYER_REGEN_ENABLED")
    a.fire("PLAYER_REGEN_ENABLED")
    got = tags(a)
    assert "event:PLAYER_REGEN_ENABLED" not in got
    regen = [t for t in got if t.endswith(":PLAYER_REGEN_ENABLED")]
    assert sorted(regen) == sorted(standing_tags("PLAYER_REGEN_ENABLED"))


def test_regen_without_honor_event_records_nothing():
    """[RED] PLAYER_REGEN_DISABLED then PLAYER_REGEN_ENABLED, with no armed event, add no row."""
    a = boot()
    a.fire("PLAYER_REGEN_DISABLED")
    a.fire("PLAYER_REGEN_ENABLED")
    assert tags(a) == []


def test_update_faction_unchanged_rank_reads_rank_only():
    """[RED] After a login read sets the rank baseline, UPDATE_FACTION with the same rank adds
    exactly its event row and one rank2800 read, and arms no delayed read."""
    a = boot()
    stage_rank(a, 3)
    a.fire("PLAYER_LOGIN")
    n = count(a)
    a.fire("UPDATE_FACTION")
    a.advance(1)
    assert tags(a, n) == ["event:UPDATE_FACTION", "rank2800:UPDATE_FACTION"]


def test_update_faction_changed_rank_reads_standing():
    """[RED] A changed rank answer adds the event row, the rank read and the five pvp reads, all
    tagged UPDATE_FACTION; a second UPDATE_FACTION with the same new rank adds only two rows."""
    a = boot()
    stage_rank(a, 3)
    a.fire("PLAYER_LOGIN")
    stage_rank(a, 4)
    n = count(a)
    a.fire("UPDATE_FACTION")
    assert sorted(tags(a, n)) == sorted(["event:UPDATE_FACTION"] + standing_tags("UPDATE_FACTION"))
    n = count(a)
    a.fire("UPDATE_FACTION")
    assert sorted(tags(a, n)) == ["event:UPDATE_FACTION", "rank2800:UPDATE_FACTION"]


def test_game_rules_changed_unchanged():
    """[GUARD] GAME_RULES_CHANGED: the event row and a hardcore read now, another at +0.5s."""
    a = boot()
    a.fire("GAME_RULES_CHANGED")
    assert tags(a) == ["event:GAME_RULES_CHANGED", "hardcore:GAME_RULES_CHANGED"]
    a.advance(0.5)
    assert tags(a)[2:] == ["hardcore:GAME_RULES_CHANGED+0.5s"]


def test_snapshot_button_unchanged():
    """[GUARD] The Probe snapshot button reads everything tagged button and prints one line."""
    a = boot()
    a.click_frame("Ironledger_ProbeKitSnapshotButton")
    got = tags(a)
    assert sorted(got) == sorted(["hardcore:button"] + standing_tags("button")
                                 + [f"currency:{i}:button" for i in KNOWN_CURRENCIES])
    lines = [l for l in a.print_calls() if "snapshot recorded" in l]
    assert len(lines) == 1


# ---- window (D3) ---------------------------------------------------------------------------

def test_opens_at_initial_login():
    """[RED] Entering the world on a first login shows Ironledger_ProbeKitTestsFrame titled "Pending tests"."""
    a = boot()
    f = open_window(a)
    assert text(f.TitleContainer.TitleText) == "Pending tests"


def test_opens_at_reload():
    """[RED] Entering the world on a UI reload shows the window."""
    a = boot()
    a.fire("PLAYER_ENTERING_WORLD", False, True)
    assert shown(a)


def test_not_on_zone_change():
    """[RED] A zone change never shows the window (a first login, as the control, does)."""
    a = boot()
    a.fire("PLAYER_ENTERING_WORLD", False, False)
    assert not shown(a)
    a.fire("PLAYER_ENTERING_WORLD", True, False)
    assert shown(a), "control: the first login must show the window"


def test_lists_every_test_in_order():
    """[RED] One entry per test, in order, with the name, who, numbered steps and saves text,
    and a footer counting them."""
    a = boot()
    tests = a.probekit_tests()
    assert tests, "ns.tests is empty or missing"
    f = open_window(a)
    assert len(f.Entries) == len(tests)
    for i, t in enumerate(tests):
        e = f.Entries[i + 1]
        assert text(e.Heading) == t["name"]
        assert text(e.Who) == t["who"]
        assert text(e.Steps) == "\n".join(f"{n}. {s}" for n, s in enumerate(t["steps"], 1))
        assert text(e.Saves) == t["saves"]
    assert text(f.Count) == f"{len(tests)} tests pending"


def test_count_singular():
    """[RED] With one test pending the footer reads "1 test pending"."""
    a = boot()
    a.probekit_set_tests([{"adr": "0709", "name": "N", "who": "W", "steps": ["a", "b"],
                           "saves": "S"}])
    f = open_window(a)
    assert text(f.Count) == "1 test pending"
    assert text(f.Entries[1].Steps) == "1. a\n2. b"


def test_empty_list_never_opens():
    """[RED] With nothing pending the window stays closed at login, and /probekit prints one
    line "No tests pending." and opens nothing."""
    a = boot()
    a.probekit_set_tests([])
    a.fire("PLAYER_ENTERING_WORLD", True, False)
    assert not shown(a)
    assert a.run_slash("/probekit") is True
    assert not shown(a)
    assert [l for l in a.print_calls() if "No tests pending." in l] != []


def test_slash_reopens_after_close():
    """[RED] /probekit shows the window again after it was closed."""
    a = boot()
    f = open_window(a)
    f.Hide(f)
    assert not shown(a)
    assert a.run_slash("/probekit") is True
    assert shown(a)


def _drag(a, f):
    f["GetPoint"] = a.lua.eval(
        "function() return 'TOPLEFT', UIParent, 'BOTTOMLEFT', 120, 480 end")
    a.run_script(f, "OnDragStart")
    a.run_script(f, "OnDragStop")


def test_drag_saves_position_at_root():
    """[RED] A drag stop saves Ironledger_ProbeKitDB.window at the DB root, and a fresh load on that saved
    file places the window there."""
    a = boot()
    f = open_window(a)
    _drag(a, f)
    assert a.probekit_db()["window"] == {"point": "TOPLEFT", "relativePoint": "BOTTOMLEFT",
                                         "x": 120, "y": 480}
    b = boot(saved_vars=a.saved_vars())
    g = open_window(b)
    p = tuple(g.GetPoint(g, 1))
    assert (p[0], p[2], p[3], p[4]) == ("TOPLEFT", "BOTTOMLEFT", 120, 480)


def test_same_on_every_character():
    """[RED] Two different characters see identical entry texts."""
    a = boot(player_name="Bob")
    b = boot(player_name="Alice", player_guid="Player-4620-0000B")
    ta, tb = entry_texts(open_window(a)), entry_texts(open_window(b))
    assert ta and ta == tb


def test_nothing_errors():
    """[RED] Login, window and slash raise nothing."""
    a = boot()
    a.fire("PLAYER_LOGIN")
    open_window(a)
    assert a.run_slash("/probekit") is True
    assert a.error_handler_calls() == []


# ---- toc ----------------------------------------------------------------------------------

def test_toc_lists_three_files_and_notes_name_no_adr():
    """[RED] The toc lists Ironledger_ProbeKit.lua, Tests.lua, Window.lua in order, keeps Ironledger_ProbeKitDB, and its
    Notes line (operator-facing in the AddOns list) names no ADR and no decision number."""
    lines = [l.strip() for l in TOC.read_text().splitlines()]
    files = [l for l in lines if l.endswith(".lua")]
    # This repository's ADR 0008 D3: the recorders load after ProbeKit's helpers (the auction-stack
    # one for issue #51).
    assert files == ["Ironledger_ProbeKit.lua", "XpBuffProbe.lua", "EncounterProbe.lua",
                     "AhStackProbe.lua", "Tests.lua", "Window.lua"]
    assert "## SavedVariables: Ironledger_ProbeKitDB" in lines
    notes = next(l for l in lines if l.startswith("## Notes:"))
    assert "ADR" not in notes.upper()
    assert not re.search(r"\b\d{4}\b", notes)
