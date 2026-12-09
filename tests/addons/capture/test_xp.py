"""Host-side specs for the Ironledger_Capture `["xp_gains"]` capture (ADRs 0117/0110).

These specs drive the **real, unmodified** addon through the mock WoW client
(`wow_addon_harness`) and assert on what it writes to `Ironledger_CaptureDB[...]["xp_gains"]`
— the append-only kill / exploration XP-grant ledger (ADR 0117).

The capture path:
  * `CHAT_MSG_COMBAT_XP_GAIN` carries **kill** XP; each message appends one entry
    `{ts, amount, restedBonus, groupBonus, source, mob}` to `["xp_gains"]`;
  * `CHAT_MSG_SYSTEM` carries **exploration** XP (`ERR_ZONE_EXPLORED_XP`) — a different
    event, see below;
  * `mob` is the slain creature's name for kills, "" (empty) for exploration;
  * the ring is bounded by `XP_GAIN_CAP = 3000` (DECIDED) — oldest dropped past the cap;
  * `PLAYER_XP_UPDATE` maintains an in-memory running total ONLY — it must NOT write a
    SavedVariables row.

**Every message literal below is VERBATIM from the client's own chat log**
(`Logs/WoWChatLog.txt`, which the addon keeps enabled per ADR 0193) — never reconstructed
from a Blizzard global string or from ADR prose. That distinction is the whole point of
this file's 2026-08-13 rewrite: the original specs invented their literals from the same
guess the parser was built from, so harness and addon agreed with each other and **two
shipped defects could not fail a test** (the ADR 0269 D4 pattern):

  1. The rested figure carries a **leading plus** and, in a party, is followed by a
     **comma** rather than the closing paren. The shipped patterns (`%((%d+) exp %a+
     bonus%)` and an entirely fictional `(rested bonus: N)`) matched neither, so 3,454
     rows recorded 0 rested XP while 1,497 of 2,130 logged lines carried a bonus.
  2. Exploration XP is a **system** message. The leg was subscribed to
     `CHAT_MSG_COMBAT_XP_GAIN` and never fired once — 108 logged discoveries, 0 rows.

The three suffix shapes the live Era 1.15 client emits, with their counts on record:

  "… experience. (+45 exp Rested bonus)"                    546
  "… experience. (+71 exp Rested bonus, +21 group bonus)"    401
  "… experience. (+21 group bonus)"                          550

Blizzard names them separately (`COMBATLOG_XPGAIN_EXHAUSTION1`,
`…_EXHAUSTION1_GROUP`, `COMBATLOG_XPGAIN_FIRSTPERSON_GROUP`); the group clause carries no
"exp", which is what keeps the two apart.
"""
from __future__ import annotations

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon


def _xp_gains(a, realm=REALM, name="Bob"):
    """The character's `["xp_gains"]` array as a Python list (parse_file yields a Lua
    array as {1:…, 2:…}; flatten to a list in key order). Empty if none yet."""
    raw = a.char(realm, name).get("xp_gains")
    if not isinstance(raw, dict):
        return []
    return [raw[k] for k in sorted(raw)]


# ── kill XP WITHOUT a rested bonus ───────────────────────────────────────────
def test_kill_xp_without_rested_bonus_is_captured():
    """A plain mob kill: amount populated, restedBonus 0, source="kill", mob name set."""
    a = load_addon()
    a.set_time(1000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 45
    assert e["restedBonus"] == 0
    assert e["source"] == "kill"
    assert e["mob"] == "Kobold Vermin"
    assert e["ts"] == 1000


# ── kill XP WITH a rested bonus ──────────────────────────────────────────────
def test_kill_xp_with_rested_bonus_breaks_out_the_bonus():
    """A rested kill: total amount AND the rested-bonus portion both captured, separately.

    ADR 0579 rewrite: the Forever client prints no rested suffix, so the share is half the
    pool's fall across the kill (450 -> 360 on a 90 XP kill = 45), settled at the next
    `PLAYER_XP_UPDATE` for the player and stamped `restedRule = 1`.
    """
    a = load_addon()
    a.set_time(2000)
    a.set_rested(450)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 90 experience.")
    a.set_rested(360)
    a.fire("PLAYER_XP_UPDATE", "player")

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 90
    assert e["restedBonus"] == 45
    assert e["restedRule"] == 1
    assert e["source"] == "kill"
    assert e["mob"] == "Kobold Vermin"


def test_kill_xp_with_rested_and_group_bonus_still_breaks_out_rested():
    """In a party the line still carries a group clause after the rested one:

        "Defias Captive dies, you gain 142 experience. (+71 exp Rested bonus, +21 group bonus)"

    ADR 0579 rewrite: the rested clause is no longer read (the share is half the pool's
    fall: 450 -> 308 = 142 spent, 71 rested); the group clause still is."""
    a = load_addon()
    a.set_time(2100)
    a.set_rested(450)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Defias Captive dies, you gain 142 experience. (+71 exp Rested bonus, +21 group bonus)")
    a.set_rested(308)
    a.fire("PLAYER_XP_UPDATE", "player")

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 142
    assert e["restedBonus"] == 71
    assert e["restedRule"] == 1
    assert e["source"] == "kill"
    assert e["mob"] == "Defias Captive"


def test_group_bonus_alone_is_not_read_as_a_rested_bonus():
    """The group clause carries NO "exp" ("+21 group bonus"), and a grouped kill with no
    rested credit emits it alone. It is a different bonus and must not be mistaken for
    rested XP — 550 of the 2,130 XP lines on record take exactly this shape."""
    a = load_addon()
    a.set_time(2200)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Defias Convict dies, you gain 142 experience. (+21 group bonus)")

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 142
    assert e["restedBonus"] == 0
    assert e["mob"] == "Defias Convict"


# ── exploration XP ───────────────────────────────────────────────────────────
def test_exploration_xp_arrives_on_chat_msg_system():
    """A zone/area discovery ding: source="exploration", mob empty, restedBonus 0.

    The discovery line (`ERR_ZONE_EXPLORED_XP`) is a SYSTEM message — it does NOT come
    on `CHAT_MSG_COMBAT_XP_GAIN`, which carries kill XP only. Confirmed twice over: the
    operator's own client log holds 108 `Discovered …: N experience gained` lines that
    the old pattern would have matched, against 0 rows ever captured; and Blizzard's own
    chat-filter consumers split the two events (ChatCleaner `Components/Experience.lua`
    matches `ERR_ZONE_EXPLORED_XP` under its `CHAT_MSG_SYSTEM` branch)."""
    a = load_addon()
    a.set_time(3000)
    a.fire("CHAT_MSG_SYSTEM",
           "Discovered Northshire Abbey: 35 experience gained")

    gains = _xp_gains(a)
    assert len(gains) == 1
    e = gains[0]
    assert e["amount"] == 35
    assert e["source"] == "exploration"
    assert e["mob"] == ""
    assert e["restedBonus"] == 0


def test_ordinary_system_chatter_creates_no_xp_row():
    """CHAT_MSG_SYSTEM carries a lot besides discoveries; only the discovery line counts."""
    a = load_addon()
    a.set_time(3100)
    for msg in ("Masaya has gone offline.",
                "Your skill in Defense has increased to 83.",
                "You are now Away.",
                "Discovered: nothing here"):
        a.fire("CHAT_MSG_SYSTEM", msg)

    assert _xp_gains(a) == []


def test_kill_xp_event_no_longer_carries_exploration():
    """The exploration branch is REMOVED from the kill event, not left as a fallback —
    108 discoveries produced 0 rows through it, so it is a proven-dead path (the ADR 0269
    D1 rule: a guarded call to something that never fires is what disguises the defect)."""
    a = load_addon()
    a.set_time(3200)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Discovered Northshire Abbey: 35 experience gained")

    assert _xp_gains(a) == []


# ── append-only ordering: multiple grants accumulate in fire order ───────────
def test_multiple_grants_append_in_order():
    a = load_addon()
    a.set_time(4000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")
    a.set_time(4001)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Mangy Wolf dies, you gain 50 experience.")

    gains = _xp_gains(a)
    assert [g["amount"] for g in gains] == [45, 50]
    assert [g["mob"] for g in gains] == ["Kobold Vermin", "Mangy Wolf"]


# ── ring-buffer cap: XP_GAIN_CAP = 3000, oldest dropped past the cap ─────────
def test_ring_buffer_respects_xp_gain_cap_of_3000():
    """Fire more than the cap; the ring must keep exactly XP_GAIN_CAP entries, evicting
    the OLDEST first (FIFO), exactly like the other append-only rings (table.remove(log,1)).
    The cap value 3000 is DECIDED in ADR 0117."""
    a = load_addon()
    cap = 3000
    overflow = 5
    for i in range(cap + overflow):
        a.set_time(10000 + i)
        # encode the index in the amount so we can verify WHICH entries survived
        a.fire("CHAT_MSG_COMBAT_XP_GAIN",
               f"Kobold Vermin dies, you gain {i + 1} experience.")

    gains = _xp_gains(a)
    assert len(gains) == cap                       # never exceeds the cap
    # FIFO eviction: the first `overflow` entries (amounts 1..overflow) are gone;
    # the survivors are amounts (overflow+1) .. (cap+overflow).
    assert gains[0]["amount"] == overflow + 1
    assert gains[-1]["amount"] == cap + overflow


# ── PLAYER_XP_UPDATE keeps an in-memory total only — NO SavedVariables row ────
def test_player_xp_update_is_registered_but_writes_no_savedvariables_row():
    """`PLAYER_XP_UPDATE` updates an in-memory `lastXpTotal` for gap detection only; it
    must NOT append to `["xp_gains"]` (no row doubling — ADR 0117 Decision).

    The bare "no row" assertion is vacuously true while the whole facet is missing, so we
    also assert the addon REGISTERED `PLAYER_XP_UPDATE` — that is the part that reds for the
    right reason now (the event isn't registered yet) and stays green once the in-memory
    total handler ships."""
    a = load_addon()
    assert a.is_registered("PLAYER_XP_UPDATE")   # the addon must register it (ADR 0117)

    a.set_time(5000)
    a.set_xp(1234, 11400)
    a.fire("PLAYER_XP_UPDATE", "player")
    a.fire("PLAYER_XP_UPDATE", "player")

    assert _xp_gains(a) == []      # not a single xp_gains row from PLAYER_XP_UPDATE


def test_player_xp_update_does_not_inflate_an_existing_ring():
    """With one real kill captured, a subsequent PLAYER_XP_UPDATE must leave the ring at
    exactly one entry (the kill) — the running total is in-memory only."""
    a = load_addon()
    a.set_time(6000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN", "Kobold Vermin dies, you gain 45 experience.")
    a.set_xp(2000, 11400)
    a.fire("PLAYER_XP_UPDATE", "player")

    assert len(_xp_gains(a)) == 1


# ── group bonus (the second clause of the same suffix) ───────────────────────
# The party bonus is a DISTINCT quantity from the rested bonus and rides the same
# line. Blizzard's own globals name them separately:
#   COMBATLOG_XPGAIN_FIRSTPERSON_GROUP    "%s dies, you gain %d experience. (+%d group bonus)"
#   COMBATLOG_XPGAIN_EXHAUSTION1_GROUP    "… (%s exp %s bonus, +%d group bonus)"
# 951 of the 2,130 XP lines on record carry one and the ledger threw every one away.
def test_group_bonus_alone_is_captured():
    a = load_addon()
    a.set_time(6000)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Defias Convict dies, you gain 142 experience. (+21 group bonus)")

    e = _xp_gains(a)[0]
    assert e["amount"] == 142
    assert e["restedBonus"] == 0
    assert e["groupBonus"] == 21


def test_rested_and_group_bonus_are_captured_separately():
    a = load_addon()
    a.set_time(6100)
    a.set_rested(450)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Defias Captive dies, you gain 142 experience. (+71 exp Rested bonus, +21 group bonus)")
    a.set_rested(308)
    a.fire("PLAYER_XP_UPDATE", "player")

    e = _xp_gains(a)[0]
    assert e["restedBonus"] == 71
    assert e["restedRule"] == 1
    assert e["groupBonus"] == 21


def test_group_bonus_is_zero_when_absent():
    a = load_addon()
    a.set_time(6200)
    a.set_rested(450)
    a.fire("CHAT_MSG_COMBAT_XP_GAIN",
           "Kobold Vermin dies, you gain 90 experience. (+45 exp Rested bonus)")
    a.set_rested(360)
    a.fire("PLAYER_XP_UPDATE", "player")

    e = _xp_gains(a)[0]
    assert e["restedBonus"] == 45
    assert e["restedRule"] == 1
    assert e["groupBonus"] == 0


def test_exploration_rows_carry_a_zero_group_bonus():
    a = load_addon()
    a.set_time(6300)
    a.fire("CHAT_MSG_SYSTEM", "Discovered Northshire Abbey: 35 experience gained")

    e = _xp_gains(a)[0]
    assert e["groupBonus"] == 0
