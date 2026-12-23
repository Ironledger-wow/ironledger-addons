"""Holdings: every character's bags and bank, cached by the addon itself (#74, this repository's
ADR 0010 D4).

Each character's bags are cached in `Ironledger_ProfessionsDB.chars[guid]` at login and on
`BAG_UPDATE_DELAYED`; its bank while the bank is open, and kept until it is next opened. The
shopping list counts the characters of the logged-in character's realm and faction, each by name
in a hover; "Can craft now" counts the logged-in character's bags alone.
"""
from __future__ import annotations

from tests.addons.professions.support import (
    ALCHEMY, GUID, body, boot, char_record, db, hovers, is_shown, put_bags, shopping_lines, view,
)
from tests.suite_defaults import FACTION, REALM_ID

AMY = f"Player-{REALM_ID}-0000B"
HORDIE = f"Player-{REALM_ID}-0000C"
ELSEWHERE = "Player-9999-0000D"
HORDE_AMY = f"Player-{REALM_ID}-0000E"


def _line(v, item_id):
    return next(x for x in shopping_lines(v) if x["item_id"] == item_id)


# ── the bags (D4.1) ────────────────────────────────────────────────────────────────────────
def test_login_caches_the_bags_with_name_realm_and_faction():
    a = boot(skills={ALCHEMY: 1}, login=False)
    put_bags(a, {2447: 4, 3371: 2})
    a.set_bag_item(5, 1, 2447, 6)          # the profession bag is carried too
    a.set_bag_item(6, 1, 2450, 9)          # a bank tab is not a bag
    before = db(a)
    assert not before or GUID not in (before["chars"] or [])
    a.login()
    me = db(a)["chars"][GUID]
    assert (me["name"], me["realm"], me["faction"]) == ("Bob", REALM_ID, FACTION)
    assert me["bags"] == {2447: 10, 3371: 2}
    assert me["bank"] is None


def test_a_bag_change_recaches_the_bags():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4})
    a.set_bag_item(0, 1, 2447, 1)
    a.set_bag_item(1, 1, 3371, 3)
    a.bag_update()
    assert db(a)["chars"][GUID]["bags"] == {2447: 1, 3371: 3}


def test_the_cache_keeps_the_remembered_profession():
    a = boot(skills={ALCHEMY: 1}, saved_vars={"Ironledger_ProfessionsDB": {
        "chars": {GUID: {"profession": "Tailoring"}}}})
    assert db(a)["chars"][GUID]["profession"] == "Tailoring"


# ── the bank (D4.2) ────────────────────────────────────────────────────────────────────────
def test_the_bank_is_cached_when_it_opens_and_again_a_beat_later():
    a = boot(skills={ALCHEMY: 1})
    a.set_bag_item(6, 1, 2447, 5)
    a.fire("BANKFRAME_OPENED")
    assert db(a)["chars"][GUID]["bank"] == {2447: 5}
    a.set_bag_item(14, 2, 3371, 7)         # the last character bank tab streams in late
    a.advance(0.3)
    assert db(a)["chars"][GUID]["bank"] == {2447: 5, 3371: 7}


def test_the_bank_is_recached_while_its_slots_change_and_open():
    a = boot(skills={ALCHEMY: 1})
    a.fire("BANKFRAME_OPENED")
    a.set_bag_item(7, 1, 2450, 2)
    a.fire("PLAYERBANKSLOTS_CHANGED", 1)
    assert db(a)["chars"][GUID]["bank"] == {2450: 2}
    a.set_bag_item(8, 1, 2450, 3)
    a.fire("BANK_TABS_CHANGED", 0)
    assert db(a)["chars"][GUID]["bank"] == {2450: 5}


def test_a_closed_bank_never_overwrites_the_cached_bank():
    a = boot(skills={ALCHEMY: 1})
    a.set_bag_item(6, 1, 2447, 5)
    a.fire("BANKFRAME_OPENED")
    a.fire("BANKFRAME_CLOSED")
    a.clear_bag_item(6, 1)                 # a closed bank reads empty
    a.advance(0.3)                         # the late read after a close reads nothing
    a.fire("PLAYERBANKSLOTS_CHANGED", 1)
    a.fire("BANK_TABS_CHANGED", 0)
    a.bag_update()
    a.login()
    assert db(a)["chars"][GUID]["bank"] == {2447: 5}


def test_the_bank_survives_a_reload():
    a = boot(skills={ALCHEMY: 1})
    a.set_bag_item(6, 1, 2447, 5)
    a.fire("BANKFRAME_OPENED")
    a.fire("BANKFRAME_CLOSED")
    a.reload()
    a.login()
    assert db(a)["chars"][GUID]["bank"] == {2447: 5}


# ── whose holdings count (D4.3) ────────────────────────────────────────────────────────────
OTHERS = {
    AMY: char_record("Amy", bags={2447: 3}, bank={3371: 1}),
    HORDIE: char_record("Hordie", bags={2447: 9}, faction="Horde"),
    ELSEWHERE: char_record("Elsewhere", bags={2447: 7}, realm=9999),
}


def test_the_shopping_list_counts_this_realm_and_faction_only():
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4}, others=OTHERS)
    a.set_bag_item(6, 1, 2447, 5)
    a.fire("BANKFRAME_OPENED")
    v = view(a, "Alchemy")
    assert _line(v, 2447)["have"] == 4 + 5 + 3
    assert _line(v, 3371)["have"] == 1
    assert _line(v, 2450)["have"] == 0


def test_have_hovers_the_holders_by_name_most_first():
    others = {AMY: char_record("Amy", bags={2447: 10}), **{k: OTHERS[k] for k in (HORDIE, ELSEWHERE)}}
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4}, others=others)
    a.run_slash("/professions")
    v = view(a, "Alchemy")
    assert [(h["name"], h["qty"]) for h in _line(v, 2447)["holders"]] == [("Amy", 10), ("Bob", 4)]
    tips = [ls for ls in hovers(a, "Shopping") if ls and ls[0] == "Held by"]
    assert ["Held by", "Amy: 10", "Bob: 4"] in tips
    flat = " ".join(" ".join(ls) for ls in hovers(a))
    assert "Hordie" not in flat and "Elsewhere" not in flat


def test_a_name_in_the_hover_escapes_its_pipes():
    a = boot(skills={ALCHEMY: 1}, others={AMY: char_record("A|cffff0000my", bags={2447: 2})})
    a.run_slash("/professions")
    assert any("A||cffff0000my: 2" in ln for ls in hovers(a, "Shopping") for ln in ls)


# ── forgetting a character (D4.3) ──────────────────────────────────────────────────────────
def test_forget_removes_that_character_on_this_realm_and_faction_only():
    others = {**OTHERS, HORDE_AMY: char_record("Amy", bags={2447: 1}, faction="Horde")}
    a = boot(skills={ALCHEMY: 1}, others=others)
    assert a.run_slash("/professions forget Amy")
    chars = db(a)["chars"]
    assert AMY not in chars
    assert HORDE_AMY in chars and HORDIE in chars and ELSEWHERE in chars
    assert any("Amy" in ln and "orgot" in ln for ln in a.chat_lines())
    assert not is_shown(a)
    assert _line(view(a, "Alchemy"), 2447)["have"] == 0


def test_forget_of_an_unknown_name_says_so_and_changes_nothing():
    a = boot(skills={ALCHEMY: 1}, others=OTHERS)
    before = db(a)
    a.run_slash("/professions forget Zed")
    assert db(a) == before
    assert any("Zed" in ln and "No character" in ln for ln in a.chat_lines())
    a.run_slash("/professions forget Hordie")    # another faction's character is not ours
    assert db(a) == before


def test_bare_professions_still_toggles():
    a = boot(skills={ALCHEMY: 1})
    a.run_slash("/professions")
    assert is_shown(a)


# ── can craft now (D4.4) ───────────────────────────────────────────────────────────────────
def test_can_craft_now_counts_the_logged_in_characters_bags_only():
    others = {AMY: char_record("Amy", bags={2447: 50, 3371: 50}, bank={3371: 50})}
    a = boot(skills={ALCHEMY: 1}, bags={2447: 4, 3371: 2}, others=others)
    a.set_bag_item(6, 1, 3371, 40)
    a.fire("BANKFRAME_OPENED")
    v = view(a, "Alchemy")
    assert v["steps"][0]["craftable_now"] == 2
    assert [s["craftable_now"] for s in v["steps"][1:]] == [None, None, None]
    a.run_slash("/professions")
    assert "Can craft 2 now" in body(a, "Details")


def test_can_craft_now_is_zero_with_empty_bags():
    v = view(boot(skills={ALCHEMY: 1}), "Alchemy")
    assert v["steps"][0]["craftable_now"] == 0
