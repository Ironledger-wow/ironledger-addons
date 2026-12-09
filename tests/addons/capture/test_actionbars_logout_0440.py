"""ADR 0440: the PLAYER_LOGOUT capture keeps the saved action-bar contents.

The client answers no contents (``HasAction`` false) during ``PLAYER_LOGOUT``, so the logout
capture must re-walk geometry only, never read contents, keep ``["actionbars"]`` bars/slots
as the last live capture wrote them, and restamp only its ``ts`` to the uiframes ``ts``.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

_SLOTS = (1, 2, 3)


def _booted(n=3):
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    for i in range(1, n + 1):
        a.seed_button(f"ActionButton{i}", i, (660.5 + 40 * i, 20.0, 36.0, 36.0))
        a.set_action(i, "spell", 100 + i)
        a.set_spell_modern(100 + i, f"Spell{i}", "icon")
    a.set_time(1_000_000)
    a.login()
    a.flush_timers()
    return a


def _client_answers_none(a, n=3):
    for i in range(1, n + 1):
        a.clear_action(i)


def test_logout_keeps_saved_contents_when_client_answers_none():
    a = _booted()
    before = a.action_bars()
    assert before is not None and len(before["slots"]) == 3
    _client_answers_none(a)
    a.set_time(1_000_050)
    a.logout()
    after = a.action_bars()
    assert after is not None
    assert after["slots"] == before["slots"]
    assert after["bars"] == before["bars"]


def test_logout_restamps_actionbars_ts_to_uiframes_ts():
    a = _booted()
    login_ts = a.action_bars()["ts"]
    _client_answers_none(a)
    a.set_time(1_000_050)
    a.logout()
    ab, uf = a.action_bars(), a.ui_frames()
    assert ab is not None
    assert uf["ts"] != login_ts
    assert ab["ts"] == uf["ts"] == 1_000_050


def test_logout_rewrites_geometry():
    a = _booted()
    a.seed_button("ActionButton1", 1, (10.0, 20.0, 50.0, 60.0))
    _client_answers_none(a)
    a.logout()
    assert a.ui_frames()["buttons"][1] == [10.0, 20.0, 50.0, 60.0]


def test_logout_never_reads_contents():
    a = _booted()
    before = a.action_bars()["slots"]
    for i in _SLOTS:
        a.set_action(i, "spell", 900 + i)
        a.set_spell_modern(900 + i, f"Other{i}", "icon2")
    a.logout()
    assert a.action_bars()["slots"] == before


def test_logout_without_saved_actionbars_writes_geometry_only():
    a = load_addon()
    a.seed_bar("ActionBar1", (660.5, 20.0, 500.0, 40.0), frame_name="MainActionBar")
    a.seed_button("ActionButton1", 1, (660.5, 20.0, 36.0, 36.0))
    a.set_action(1, "spell", 133)
    a.set_spell_modern(133, "Fireball", "icon")
    a.logout()
    assert a.ui_frames() is not None
    assert "actionbars" not in a.char()


def test_live_triggers_still_capture_contents():
    a = _booted()
    a.set_action(2, "spell", 777)
    a.set_spell_modern(777, "Changed", "icon3")
    a.clear_action(3)
    a.actionbar_slot_changed()
    a.flush_timers()
    slots = a.action_bars()["slots"]
    assert slots[2]["id"] == 777 and slots[2]["name"] == "Changed"
    assert 3 not in slots


def test_schema_version_is_111():
    a = load_addon()
    a.login()
    a.flush_timers()
    assert SCHEMA_VERSION >= 111
    assert a.db()["v"] == SCHEMA_VERSION
