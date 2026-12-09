"""Host-side RED specs for the Ironledger_Capture PvP record (ADRs 0124/0110).

These drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on the three PvP sections ADR 0124 says it must emit:

  * ``["pvpKills"]``    — append-only ring (cap ``PVP_KILL_CAP`` = 500, FIFO), one entry
    per ``CHAT_MSG_COMBAT_HONOR_GAIN``: ``{ts, victim, victimRank, honor}`` parsed from
    the event's arg1 message string.
  * ``["pvpStanding"]`` — latest-wins snapshot (wholesale overwrite), refreshed on
    ``PLAYER_LOGIN`` / ``HONOR_XP_UPDATE`` (fallback ``PLAYER_ENTERING_WORLD``):
    ``{ts, rank, rankName, rankProgress, honorThisWeek, honorLastWeek, honorCurrency,
    kills, killsToday, killsYesterday}``, gathered via pcall-guarded Era honor reads. If
    the core rank API is absent (pcall fails) the snapshot is skipped WITHOUT clobbering a
    prior one.
  * ``["bgResults"]``   — append-only ring (cap ``BG_RESULT_CAP`` = 200, FIFO), one entry
    per completed BG on ``UPDATE_BATTLEFIELD_SCORE`` (end-state confirmed via the
    scoreboard): ``{ts, map, win, objectives, honorEarned, kills, deaths, healingDone,
    damageDone}``.

At authoring time the addon has NO PvP capture (no ``CHAT_MSG_COMBAT_HONOR_GAIN`` /
``HONOR_XP_UPDATE`` / ``UPDATE_BATTLEFIELD_SCORE`` registration, no pvp* section), so
every test here is RED because the feature is MISSING — the events don't dispatch and the
sections stay nil. GREEN once the implementer adds the three capture paths. The harness
PvP mocks (``tests/wow_addon_harness.py``) import cleanly, so the red is the missing
capture, never a broken mock.
"""
from __future__ import annotations


from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# Ring-buffer caps the implementer is bound to (ADR 0124: PVP_KILL_CAP 500, BG_RESULT_CAP
# 200). Pinned here so the FIFO-cap tests are deterministic. A different value is a spec
# change → back to the ADR, not a silent test edit.
PVP_KILL_CAP = 500
BG_RESULT_CAP = 200


# ── honor kills: parse victim / rank / honor from the message ────────────────
def test_honor_kill_with_rank_appends_one_parsed_entry():
    a = load_addon()
    a.set_time(1100)
    a.honor_kill("Gankalot", 42, rank="Grunt")
    kills = a.pvp_kills()
    assert len(kills) == 1
    k = kills[0]
    assert k["victim"] == "Gankalot"
    assert k["victimRank"] == "Grunt"
    assert k["honor"] == 42
    assert k["ts"] == 1100


def test_honor_kill_multiword_rank_is_parsed_whole():
    """A multi-word rank ("Knight-Lieutenant") must parse in full — the rank runs up to
    the " (Estimated Honor Points:" tail, not the first space."""
    a = load_addon()
    a.set_time(1200)
    a.honor_kill("Highlord", 137, rank="Knight-Lieutenant")
    k = a.pvp_kills()[0]
    assert k["victimRank"] == "Knight-Lieutenant"
    assert k["honor"] == 137


def test_honor_kill_without_rank_has_none_rank_but_parses_honor():
    """A no-rank honor line (low-level / rankless victim) → victimRank None, honor still
    parsed (ADR 0124: victimRank nil when absent)."""
    a = load_addon()
    a.set_time(1300)
    a.honor_kill("Lowbie", 5)                       # no rank arg → rankless message shape
    k = a.pvp_kills()[0]
    assert k["victim"] == "Lowbie"
    # rankless kill → victimRank is nil, so the field is simply absent from the Lua entry
    # (ADR 0124: "victimRank nil when absent"), read back as None via .get like every other
    # optional field in this addon.
    assert k.get("victimRank") is None
    assert k["honor"] == 5


def test_non_honor_message_appends_nothing():
    """A CHAT_MSG_COMBAT_HONOR_GAIN payload that matches no honor pattern appends nothing.
    Paired with a real honor line (positive control) so this reds on the missing feature,
    not vacuously: only the well-formed kill may land."""
    a = load_addon()
    a.set_time(1400)
    a.honor_gain("You have gained a level!")        # not an honor-kill line → ignored
    a.honor_kill("RealVictim", 20, rank="Scout")    # a real line → the one entry
    kills = a.pvp_kills()
    assert len(kills) == 1
    assert kills[0]["victim"] == "RealVictim"


def test_two_honor_kills_append_in_order():
    a = load_addon()
    a.set_time(1000); a.honor_kill("First", 10, rank="Private")
    a.set_time(1100); a.honor_kill("Second", 20, rank="Grunt")
    kills = a.pvp_kills()
    assert [k["victim"] for k in kills] == ["First", "Second"]
    assert [k["ts"] for k in kills] == [1000, 1100]


def test_honor_gain_event_is_registered():
    """The addon must subscribe to CHAT_MSG_COMBAT_HONOR_GAIN (ADR 0124 kill capture)."""
    a = load_addon()
    assert a.is_registered("CHAT_MSG_COMBAT_HONOR_GAIN")


# ── battleground results: append on end-state score update ───────────────────
def test_bg_result_appended_on_score_update():
    a = load_addon()
    a.set_time(5000)
    a.set_bg_score(map="Warsong Gulch", win=True, objectives=3, honor_earned=250,
                   kills=12, deaths=4, healing_done=8000, damage_done=60000)
    a.battlefield_score_update()
    bgs = a.bg_results()
    assert len(bgs) == 1
    r = bgs[0]
    assert r["map"] == "Warsong Gulch"
    assert bool(r["win"]) is True
    assert r["objectives"] == 3
    assert r["honorEarned"] == 250
    assert r["kills"] == 12
    assert r["deaths"] == 4
    assert r["healingDone"] == 8000
    assert r["damageDone"] == 60000
    assert r["ts"] == 5000


def test_bg_loss_records_win_false():
    a = load_addon()
    a.set_time(5100)
    a.set_bg_score(map="Arathi Basin", win=False, kills=3, deaths=7)
    a.battlefield_score_update()
    r = a.bg_results()[0]
    assert r["map"] == "Arathi Basin"
    assert bool(r["win"]) is False


def test_two_bgs_append_in_order():
    a = load_addon()
    a.set_time(5200); a.set_bg_score(map="Warsong Gulch", win=True)
    a.battlefield_score_update()
    a.set_time(5300); a.set_bg_score(map="Alterac Valley", win=False)
    a.battlefield_score_update()
    bgs = a.bg_results()
    assert [r["map"] for r in bgs] == ["Warsong Gulch", "Alterac Valley"]
    assert [r["ts"] for r in bgs] == [5200, 5300]


def test_battlefield_score_event_is_registered():
    """The addon must subscribe to UPDATE_BATTLEFIELD_SCORE (ADR 0124 BG capture)."""
    a = load_addon()
    assert a.is_registered("UPDATE_BATTLEFIELD_SCORE")


# ── ring-buffer FIFO caps ────────────────────────────────────────────────────
def test_pvp_kill_ring_capped_at_500_fifo():
    a = load_addon()
    a.set_time(1000)
    for i in range(1, PVP_KILL_CAP + 1):
        a.honor_kill(f"Victim{i}", i, rank="Grunt")
    kills = a.pvp_kills()
    assert len(kills) == PVP_KILL_CAP
    assert kills[0]["victim"] == "Victim1"          # full to the cap, oldest still present

    # One past the cap drops the oldest (FIFO).
    a.honor_kill("Overflow", 999, rank="Grunt")
    kills = a.pvp_kills()
    assert len(kills) == PVP_KILL_CAP
    assert kills[0]["victim"] == "Victim2"          # Victim1 pruned
    assert kills[-1]["victim"] == "Overflow"


def test_bg_result_ring_capped_at_200_fifo():
    a = load_addon()
    a.set_time(1000)
    for i in range(1, BG_RESULT_CAP + 1):
        a.set_bg_score(map=f"BG{i}", win=(i % 2 == 0))
        a.battlefield_score_update()
    bgs = a.bg_results()
    assert len(bgs) == BG_RESULT_CAP
    assert bgs[0]["map"] == "BG1"

    a.set_bg_score(map="Overflow", win=True)
    a.battlefield_score_update()
    bgs = a.bg_results()
    assert len(bgs) == BG_RESULT_CAP
    assert bgs[0]["map"] == "BG2"                    # BG1 pruned
    assert bgs[-1]["map"] == "Overflow"


# ── independence / empty-state ───────────────────────────────────────────────
def test_a_kill_alone_creates_neither_standing_nor_bg_sections():
    """The three sections are independent: an honor kill populates only ``pvpKills`` —
    ``pvpStanding`` / ``bgResults`` stay nil until their own triggers fire (ADR 0124)."""
    a = load_addon()
    a.set_time(1100)
    a.honor_kill("Solo", 15, rank="Private")
    assert len(a.pvp_kills()) == 1                   # RED: fails here (feature missing)
    assert a.pvp_standing() is None
    assert a.bg_results() == []


def test_character_with_no_pvp_activity_has_all_sections_nil():
    """A character who never PvPs writes none of the three sections — no empty-array
    overhead (ADR 0124). Paired with an ACTIVE control (an honor kill) so this reds on the
    missing feature rather than passing vacuously."""
    idle = load_addon()
    idle.login()                                     # non-PvP login cascade only
    assert idle.pvp_kills() == []
    assert idle.pvp_standing() is None
    assert idle.bg_results() == []

    active = load_addon()
    active.honor_kill("Target", 25, rank="Grunt")
    assert len(active.pvp_kills()) == 1              # RED: fails here (feature missing)


def test_schema_version_stamped_after_pvp_capture():
    """After a PvP capture the SavedVariables carry the derived schema version (imported
    from the harness, never hardcoded, so a green-phase bump doesn't drag this pin)."""
    a = load_addon()
    a.honor_kill("Target", 25, rank="Grunt")
    assert a.db().get("v") == SCHEMA_VERSION
