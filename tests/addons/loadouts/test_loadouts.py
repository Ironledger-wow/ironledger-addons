"""Host-side RED specs for ADR 0417 (the `Ironledger_Loadouts` addon), authored by red-phase (ADR 0139) from
the synthesized plan (`0417_red_plan.md`) and the three design lenses' reports (tags in each
docstring: L1 contract, L2 adversarial, L3 stateful; `[D9]` = pinned by the ADR's own binding
detail where no lens wrote the test).

They drive the REAL, unmodified `addons/Ironledger_Loadouts` through the mock WoW client
(`tests/wow_addon_harness.py`) and assert on the emitted `Ironledger_LoadoutsDB`:

    Ironledger_LoadoutsDB = { v = 1, products = { [agentUID] = {
        account = { ts, macros = { {name, icon, body}, ... } },
        chars   = { ["<realm>.<name>"] = { realm, name, ts, macros = { ... } } } } } }

Every test is [RED] at authoring time: `addons/Ironledger_Loadouts` does not exist, so booting it raises
on the missing toc (the same posture as Ironledger_Walk's loader). No test is a guard.
"""
from __future__ import annotations

import json

import pytest

from tests.suite_defaults import REALM
from tests.wow_addon_harness import load_addon

BETA = "wow_classic_beta"
OTHER = "wow_other_test"
KEY = f"{REALM}.Bob"


def m(name, icon=1, body=""):
    return {"name": name, "icon": icon, "body": body}


def cset(realm, name, macros, ts=100):
    return {"realm": realm, "name": name, "ts": ts, "macros": list(macros)}


def bucket(chars=None, account=None):
    out = {"chars": {f"{c['realm']}.{c['name']}": c for c in (chars or [])}}
    if account is not None:
        out["account"] = account
    return out


def db(**products):
    """`Ironledger_LoadoutsDB` staged as `saved_vars`; product names are passed as beta=/other= bucket kwargs."""
    return {"Ironledger_LoadoutsDB": {"v": 1, "products": {
        {"beta": BETA, "other": OTHER}[k]: v for k, v in products.items()}}}


def boot(product=BETA, saved=None, name="Bob", realm=REALM, **kw):
    cvars = {"agentUID": product} if product is not None else None
    return load_addon(loadouts_only=True, player_name=name, realm=realm, cvars=cvars,
                      saved_vars=saved, **kw)


def names(macros):
    return [x["name"] for x in macros]


def any_sets(database):
    if not database:
        return False
    for b in (database.get("products") or {}).values():
        if b.get("chars") or (b.get("account") or {}).get("macros"):
            return True
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# D2 / D9: capture
# ═══════════════════════════════════════════════════════════════════════════════
def test_loadouts_capture_writes_character_set_in_list_order():
    """[RED] [L1,L3] The core capture: character macros (index 121+) with name/icon/body in list
    order, stamped with ts, filed under the product bucket; bodies with newlines survive."""
    a = boot()
    a.set_time(1000)
    a.set_macros(account=[], character=[m("Heal", 132, "/cast Heal"),
                                        m("Pull", 133, "/cast Pull\n/p go")])
    a.login()
    a.flush_timers()
    s = a.loadouts_set(BETA)
    assert s["realm"] == REALM and s["name"] == "Bob" and s["ts"] == 1000
    assert s["macros"] == [m("Heal", 132, "/cast Heal"), m("Pull", 133, "/cast Pull\n/p go")]
    assert a.loadouts_db()["v"] == 1


def test_loadouts_capture_writes_account_set_from_indexes_1_to_account_count():
    """[RED] [L1,L3] The account set is indexes 1..numAccount, stamped, in the product bucket;
    no account macro leaks into the character set."""
    a = boot()
    a.set_time(1000)
    a.set_macros(account=[m("Mount", 1, "/dismount"), m("Rez", 2, "/cast Rez")],
                 character=[m("Heal", 3, "x")])
    a.login()
    a.flush_timers()
    acct = a.loadouts_account(BETA)
    assert acct["macros"] == [m("Mount", 1, "/dismount"), m("Rez", 2, "/cast Rez")]
    assert acct["ts"] == 1000
    assert names(a.loadouts_set(BETA)["macros"]) == ["Heal"]


def test_loadouts_character_macros_read_from_index_121_whatever_the_account_count():
    """[RED] [L2,L3] The character walk starts at MAX_ACCOUNT_MACROS+1, never at count+1; an
    uncounted decoy at index 3 and a naive 1..(numAccount+numCharacter) loop are both caught."""
    a = boot()
    a.set_macros(account=[m("X1"), m("X2")], character=[m("Y1"), m("Y2"), m("Y3")])
    a.set_macro(3, "Decoy", 9, "/decoy")
    a.login()
    a.flush_timers()
    assert names(a.loadouts_account(BETA)["macros"]) == ["X1", "X2"]
    assert names(a.loadouts_set(BETA)["macros"]) == ["Y1", "Y2", "Y3"]


def test_loadouts_limits_120_account_30_character_all_captured_in_order():
    """[RED] [L2] The full lists (120 account, 30 character) are captured, first and last intact."""
    a = boot()
    a.set_macros(account=[m(f"A{i}", i, f"/a{i}") for i in range(1, 121)],
                 character=[m(f"C{i}", 1000 + i, f"/c{i}") for i in range(1, 31)])
    a.login()
    a.flush_timers()
    acct = a.loadouts_account(BETA)["macros"]
    chars = a.loadouts_set(BETA)["macros"]
    assert len(acct) == 120 and acct[0] == m("A1", 1, "/a1") and acct[119]["name"] == "A120"
    assert len(chars) == 30 and chars[0]["name"] == "C1" and chars[29] == m("C30", 1030, "/c30")


def test_loadouts_empty_macro_lists_are_written_as_present_empty_sets():
    """[RED] [L1,L2,L3] A character with no macros is a real state: both sets are written, stamped,
    with a PRESENT empty `macros` (unlike an empty spellbook)."""
    a = boot()
    a.set_time(1000)
    a.set_macros(account=[], character=[])
    a.login()
    a.flush_timers()
    s = a.loadouts_set(BETA)
    assert s is not None and s["ts"] == 1000 and s["macros"] == []
    raw = a.loadouts_db()["products"][BETA]
    assert "macros" in raw["chars"][KEY]
    assert "macros" in raw["account"] and raw["account"]["ts"] == 1000


def test_loadouts_macro_info_hole_or_nameless_index_is_skipped_and_walk_continues():
    """[RED] [L2,D9] An index that answers nil, or answers no name, is skipped and the walk
    continues: the array stays 1..n with no fabricated entry."""
    a = boot()
    a.set_macros(character=[m("M1"), None, {"icon": 9, "body": "zz"}, m("M4")])
    a.login()
    a.flush_timers()
    raw = a.loadouts_db()["products"][BETA]["chars"][KEY]["macros"]
    assert sorted(raw) == [1, 2]
    assert [raw[1]["name"], raw[2]["name"]] == ["M1", "M4"]


def test_loadouts_empty_body_is_kept():
    """[RED] [D9] An empty body is kept as an empty string, not dropped."""
    a = boot()
    a.set_macros(character=[m("Blank", 5, "")])
    a.login()
    a.flush_timers()
    assert a.loadouts_set(BETA)["macros"] == [{"name": "Blank", "icon": 5, "body": ""}]


def test_loadouts_macro_api_error_leaves_previous_set_untouched():
    """[RED] [L2] A read that errors is not an empty read: it writes nothing and the prior set
    stands, ts included."""
    prior = db(beta=bucket(chars=[cset(REALM, "Bob", [m("Old", 1, "/old")], ts=500)]))
    a = boot(saved=prior)
    a.set_macro_api_error(True)
    a.login()
    a.flush_timers()
    s = a.loadouts_set(BETA)
    assert s["ts"] == 500 and names(s["macros"]) == ["Old"]


@pytest.mark.parametrize("uid", [None, ""])
def test_loadouts_missing_or_empty_agentuid_writes_nothing(uid):
    """[RED] [L2,L3] A nil or empty `agentUID` writes nothing: an unstamped set could never be
    ingested, and no product is ever guessed."""
    a = boot(product=uid)
    a.set_macros(character=[m("M1")])
    a.login()
    a.flush_timers()
    assert not any_sets(a.loadouts_db())


def test_loadouts_update_macros_burst_is_debounced_to_one_capture():
    """[RED] [L1,L2,L3] A burst of UPDATE_MACROS makes one read pass, after the debounce timer;
    nothing is read before it fires. (The window itself is not pinned.)"""
    a = boot()
    a.set_macros(character=[m("A")])
    a.login()
    a.flush_timers()
    n0 = a.macro_list_read_count()
    a.set_macros(character=[m("A"), m("B")])
    a.set_time(2000)
    for _ in range(5):
        a.update_macros()
    assert a.macro_list_read_count() == n0
    assert names(a.loadouts_set(BETA)["macros"]) == ["A"]
    a.flush_timers()
    assert a.macro_list_read_count() == n0 + 1
    s = a.loadouts_set(BETA)
    assert names(s["macros"]) == ["A", "B"] and s["ts"] == 2000
    a.flush_timers()
    assert a.macro_list_read_count() == n0 + 1


def test_loadouts_recapture_replaces_whole_set_and_shrinks_when_a_macro_is_deleted():
    """[RED] [L2,L3] Latest-wins: a recapture replaces the set wholesale (deleted macro gone, edited
    body updated, ts restamped)."""
    a = boot()
    a.set_time(1000)
    a.set_macros(character=[m("A", 1, "x"), m("B", 2, "y"), m("C", 3, "z")])
    a.login()
    a.flush_timers()
    a.set_macros(character=[m("A", 1, "x2"), m("C", 3, "z")])
    a.set_time(2000)
    a.update_macros()
    a.flush_timers()
    s = a.loadouts_set(BETA)
    assert s["ts"] == 2000 and s["macros"] == [m("A", 1, "x2"), m("C", 3, "z")]


def test_loadouts_second_character_keeps_first_set_and_replaces_account_set_in_its_bucket():
    """[RED] [L1,L2,L3, rewritten to D9 buckets] Another character's set is kept untouched; the
    account set is latest-wins WITHIN its product bucket."""
    old = db(beta=bucket(chars=[cset(REALM, "Alt", [m("AltHeal")], ts=100)],
                         account={"ts": 100, "macros": [m("Old")]}))
    a = boot(saved=old)
    a.set_time(5000)
    a.set_macros(account=[m("New")], character=[m("BobHeal")])
    a.login()
    a.flush_timers()
    alt = a.loadouts_set(BETA, REALM, "Alt")
    assert alt["ts"] == 100 and names(alt["macros"]) == ["AltHeal"]
    assert names(a.loadouts_set(BETA)["macros"]) == ["BobHeal"]
    acct = a.loadouts_account(BETA)
    assert names(acct["macros"]) == ["New"] and acct["ts"] == 5000


def test_loadouts_login_under_one_product_does_not_change_another_products_account_set():
    """[RED] [OVERRIDE of the account-set tests, D9] A login under product B writes B's bucket and
    leaves product A's carried account set and character sets exactly as they were."""
    other_bucket = bucket(chars=[cset("Mirage", "Zed", [m("ZedMacro")], ts=50)],
                        account={"ts": 50, "macros": [m("OtherAcct")]})
    a = boot(product=BETA, saved=db(other=other_bucket))
    a.set_macros(account=[m("BetaAcct")], character=[m("BobHeal")])
    a.login()
    a.flush_timers()
    assert a.loadouts_db()["products"][OTHER] == {
        "chars": {"Mirage.Zed": {"realm": "Mirage", "name": "Zed", "ts": 50,
                                 "macros": {1: m("ZedMacro")}}},
        "account": {"ts": 50, "macros": {1: m("OtherAcct")}}}
    assert names(a.loadouts_account(BETA)["macros"]) == ["BetaAcct"]


def test_loadouts_never_reads_edit_mode_or_touches_ironledger_capture_db_when_alone():
    """[RED] [L2,L3] Ironledger_Loadouts alone makes no C_EditMode read, writes no Ironledger_CaptureDB, and
    keeps no edit-mode data in its own file."""
    a = boot()
    a.set_edit_mode_layouts(3, [{"layoutName": "Mine", "layoutType": 1, "systems": []}])
    a.set_macros(character=[m("A")])
    a.login()
    a.update_macros()
    a.flush_timers()
    assert a.editmode_read_call_count() == 0
    assert a.g.Ironledger_CaptureDB is None
    assert "edit" not in json.dumps(a.loadouts_db(), default=str).lower()


def test_loadouts_beside_ironledger_capture_the_only_edit_mode_reader_is_ironledger_capture():
    """[RED] [L3] Booted with Ironledger_Capture, exactly one GetLayouts read happens (Ironledger_Capture's),
    no macros leak into Ironledger_CaptureDB, and no edit-mode / action-bar data into Ironledger_LoadoutsDB."""
    a = load_addon(loadouts=True, cvars={"agentUID": BETA})
    a.set_edit_mode_layouts(3, [{"layoutName": "Mine", "layoutType": 1, "systems": []}])
    a.set_macros(character=[m("A")])
    a.login()
    a.flush_timers()
    assert a.editmode_read_call_count() == 1
    assert "macros" not in a.char()
    dump = json.dumps(a.loadouts_db(), default=str).lower()
    assert "editmode" not in dump and "actionbars" not in dump
    assert names(a.loadouts_set(BETA)["macros"]) == ["A"]


# ═══════════════════════════════════════════════════════════════════════════════
# D3 / D9: the Load button on the macro window
# ═══════════════════════════════════════════════════════════════════════════════
def test_load_button_created_once_on_macroframe_with_text_and_parent():
    """[RED] [L1,L2,L3] Load-on-demand: MacroFrame does not exist at login; once Blizzard_MacroUI
    loads, one `Load macros` button is a child of MacroFrame, however often the window is shown."""
    a = boot()
    a.define_macro_frame(load_on_demand=True)
    a.login()
    assert a.frame_state("Ironledger_LoadoutsLoadButton") is None
    a.show_macro_frame()
    a.hide_macro_frame()
    a.show_macro_frame()
    a.hide_macro_frame()
    a.show_macro_frame()
    assert a.frame_count_by_name("Ironledger_LoadoutsLoadButton") == 1
    st = a.frame_state("Ironledger_LoadoutsLoadButton")
    assert st["text"] == "Load macros" and st["parent_is_macro_frame"] and st["shown"]
    assert st["enabled"] is True


def test_load_button_is_created_at_login_when_macroframe_already_exists():
    """[RED] [L3] The converse order: MacroFrame already loaded before login gives the one button."""
    a = boot()
    a.define_macro_frame()
    a.login()
    assert a.frame_count_by_name("Ironledger_LoadoutsLoadButton") == 1
    assert a.frame_state("Ironledger_LoadoutsLoadButton")["parent_is_macro_frame"]


def test_load_button_disabled_in_combat_and_reenabled_after():
    """[RED] [L1,L2,L3] The button is disabled under InCombatLockdown, refreshed on show and on
    PLAYER_REGEN_DISABLED / PLAYER_REGEN_ENABLED."""
    a = boot()
    a.define_macro_frame()
    a.login()
    a.set_in_combat(True)
    a.show_macro_frame()
    assert a.frame_state("Ironledger_LoadoutsLoadButton")["enabled"] is False
    a.set_in_combat(False)
    a.fire("PLAYER_REGEN_ENABLED")
    assert a.frame_state("Ironledger_LoadoutsLoadButton")["enabled"] is True
    a.set_in_combat(True)
    a.fire("PLAYER_REGEN_DISABLED")
    assert a.frame_state("Ironledger_LoadoutsLoadButton")["enabled"] is False
    a.set_in_combat(False)
    a.hide_macro_frame()
    a.show_macro_frame()
    assert a.frame_state("Ironledger_LoadoutsLoadButton")["enabled"] is True


def test_load_button_click_opens_context_menu_with_one_row_per_other_set():
    """[RED] [L2,L3,D9] Clicking the button opens a MenuUtil context menu with one CreateButton
    row per captured set, labelled `<name> - <realm> (<n> macros)`."""
    saved = db(beta=bucket(chars=[cset(REALM, "Bob", [m("a")]),
                                  cset(REALM, "Alice", [m("x"), m("y"), m("z")])]))
    a = boot(saved=saved)
    a.define_macro_frame()
    a.login()
    a.show_macro_frame()
    assert a.open_load_menu() == [f"Alice - {REALM} (3 macros)"]
    assert a.menu_open_count() == 1


def test_load_button_menu_is_empty_when_only_the_current_character_is_captured():
    """[RED] [L2] Nothing else captured: no rows, no error, nothing created."""
    saved = db(beta=bucket(chars=[cset(REALM, "Bob", [m("a")])]))
    a = boot(saved=saved)
    a.define_macro_frame()
    a.login()
    a.show_macro_frame()
    assert a.open_load_menu() == []
    assert a.loadouts_menu_entries() == []
    assert a.create_macro_calls() == []


def test_load_menu_entries_cover_every_product_sorted_by_name_then_realm_without_current():
    """[RED] [L1,L2,L3] menuEntries: every captured set in ANY product except the current
    realm+name, labelled with the character macro count (`1 macro` singular), sorted by name then
    realm; carries key, product and count."""
    saved = {"Ironledger_LoadoutsDB": {"v": 1, "products": {
        BETA: bucket(chars=[cset(REALM, "Bob", [m("a"), m("b")]),
                            cset(REALM, "Alice", [m("a"), m("b"), m("c")]),
                            cset("Faerlina", "Alice", [m("a")]),
                            cset(REALM, "Cleo", [])]),
        OTHER: bucket(chars=[cset("Mirage", "Zed", [m("a")])]),
    }}}
    a = boot(saved=saved)
    entries = a.loadouts_menu_entries()
    assert [e["label"] for e in entries] == [
        f"Alice - {REALM} (3 macros)", "Alice - Faerlina (1 macro)",
        f"Cleo - {REALM} (0 macros)", "Zed - Mirage (1 macro)"]
    assert [(e["product"], e["key"], e["count"]) for e in entries] == [
        (BETA, f"{REALM}.Alice", 3), (BETA, "Faerlina.Alice", 1),
        (BETA, f"{REALM}.Cleo", 0), (OTHER, "Mirage.Zed", 1)]


def test_load_menu_excludes_only_the_exact_current_realm_and_name():
    """[RED] [L2,L3] The same name on another realm stays in the menu."""
    saved = db(beta=bucket(chars=[cset(REALM, "Bob", [m("a")]),
                                  cset("Mirage", "Bob", [m("a"), m("b")])]))
    a = boot(saved=saved)
    assert [e["label"] for e in a.loadouts_menu_entries()] == ["Bob - Mirage (2 macros)"]


def test_load_menu_is_read_live_so_a_set_captured_this_session_appears():
    """[RED] [L2,L3] The entries are the file's current contents, not a snapshot from login: an
    Alice set written into the file later shows up on the next menu."""
    a = boot(saved=db(beta=bucket(chars=[])))
    a.login()
    a.flush_timers()
    assert a.loadouts_menu_entries() == []
    a.g.Ironledger_LoadoutsDB["products"][BETA]["chars"][f"{REALM}.Alice"] = a._py_to_lua(
        cset(REALM, "Alice", [m("a")]))
    assert [e["label"] for e in a.loadouts_menu_entries()] == [f"Alice - {REALM} (1 macro)"]


# ═══════════════════════════════════════════════════════════════════════════════
# D3 / D9: Load
# ═══════════════════════════════════════════════════════════════════════════════
def alice(macros, account=None, product="beta"):
    return db(**{product: bucket(chars=[cset(REALM, "Alice", macros)],
                                 account={"ts": 100, "macros": account or []})})


def test_load_creates_character_macros_then_account_macros_in_set_order():
    """[RED] [L1,L2,L3] Picked from the menu: the set's character macros are created per-character
    first, in set order, then the same bucket's account macros as account macros; one chat line."""
    a = boot(saved=alice([m("A", 1, "a"), m("B", 2, "b")], account=[m("Mnt", 3, "m")]))
    a.define_macro_frame()
    a.login()
    a.show_macro_frame()
    assert a.open_load_menu() == [f"Alice - {REALM} (2 macros)"]
    a.pick_menu(f"Alice - {REALM} (2 macros)")
    assert a.create_macro_calls() == [("A", 1, "a", True), ("B", 2, "b", True),
                                      ("Mnt", 3, "m", False)]
    assert a.macro_mutations() == []
    assert a.chat_lines() == ["Ironledger_Loadouts: created 3 macros."]


def test_load_takes_account_macros_from_the_chosen_sets_own_product_bucket():
    """[RED] [D9] A set from another product loads with ITS bucket's account macros, never the
    current product's."""
    saved = {"Ironledger_LoadoutsDB": {"v": 1, "products": {
        BETA: bucket(chars=[], account={"ts": 100, "macros": [m("BetaAcct")]}),
        OTHER: bucket(chars=[cset("Mirage", "Zed", [m("ZedMacro")])],
                    account={"ts": 100, "macros": [m("OtherAcct")]}),
    }}}
    a = boot(saved=saved)
    a.loadouts_load(OTHER, "Mirage.Zed")
    assert a.create_macro_calls() == [("ZedMacro", 1, "", True), ("OtherAcct", 1, "", False)]


def test_load_skips_names_already_present_never_edits_and_reports_them():
    """[RED] [L1,L2,L3] An exact-name match in the same scope is skipped ("exists"), nothing is
    edited or deleted, and the one chat line names each skip."""
    a = boot(saved=alice([m("Heal", 1, "new"), m("Pull", 2, "p")],
                         account=[m("Mount", 3, "m"), m("Rez", 4, "r")]))
    a.set_macros(account=[m("Mount", 3, "mine-a")], character=[m("Heal", 1, "mine")])
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 2
    assert skipped == [{"name": "Heal", "reason": "exists"}, {"name": "Mount", "reason": "exists"}]
    assert a.create_macro_calls() == [("Pull", 2, "p", True), ("Rez", 4, "r", False)]
    assert a.macro_mutations() == []
    assert a.macro_info(121) == ("Heal", 1, "mine")
    assert a.chat_lines() == ["Ironledger_Loadouts: created 2 macros. Skipped Heal (already present)."
                              " Skipped Mount (already present)."]


def test_load_a_single_creation_reads_singular():
    """[RED] [D9] `1 macro` singular in the chat line."""
    a = boot(saved=alice([m("Only")]))
    a.loadouts_load(BETA, f"{REALM}.Alice")
    assert a.chat_lines() == ["Ironledger_Loadouts: created 1 macro."]


def test_load_stops_at_character_limit_30_and_reports_limit_without_attempting_more():
    """[RED] [L1,L2,L3] With room for two, the rest are skipped "limit" and CreateMacro is not even
    called for them."""
    a = boot(saved=alice([m(f"n{i}") for i in range(1, 6)]))
    a.set_macros(character=[m(f"c{i}") for i in range(1, 29)])
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 2
    assert skipped == [{"name": f"n{i}", "reason": "limit"} for i in (3, 4, 5)]
    assert [c[0] for c in a.create_macro_calls()] == ["n1", "n2"]
    assert a.macro_counts()[1] == 30
    assert a.chat_lines() == ["Ironledger_Loadouts: created 2 macros. Skipped n3 (limit reached)."
                              " Skipped n4 (limit reached). Skipped n5 (limit reached)."]


def test_load_stops_at_account_limit_120_with_one_free():
    """[RED] [L1,L3] 119 account macros leave room for exactly one more."""
    a = boot(saved=alice([], account=[m("x1"), m("x2")]))
    a.set_macros(account=[m(f"A{i}") for i in range(1, 120)])
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 1 and skipped == [{"name": "x2", "reason": "limit"}]
    assert [c[0] for c in a.create_macro_calls()] == ["x1"]
    assert a.macro_counts()[0] == 120


def test_load_account_limit_is_independent_of_character_room():
    """[RED] [L2] A full account list does not stop character creates, and full account room is
    not consumed by them: 2 character creates, 0 account attempts, 3 account limit skips."""
    a = boot(saved=alice([m("C1"), m("C2")], account=[m("N1"), m("N2"), m("N3")]))
    a.set_macros(account=[m(f"A{i}") for i in range(1, 121)], character=[])
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 2
    assert a.create_macro_calls() == [("C1", 1, "", True), ("C2", 1, "", True)]
    assert skipped == [{"name": n, "reason": "limit"} for n in ("N1", "N2", "N3")]


def test_load_duplicate_names_inside_a_set_create_only_the_first():
    """[RED] [L2,L3] The name check is re-evaluated per macro: the second `Dup` is skipped "exists"."""
    a = boot(saved=alice([m("Dup", 1, "/1"), m("Dup", 2, "/2")]))
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 1 and skipped == [{"name": "Dup", "reason": "exists"}]
    assert a.create_macro_calls() == [("Dup", 1, "/1", True)]


def test_load_name_match_is_exact_and_case_sensitive():
    """[RED] [L2] `heal` and `Heal ` are different names from `Heal`: both are created."""
    a = boot(saved=alice([m("heal"), m("Heal ")]))
    a.set_macros(character=[m("Heal")])
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 2 and skipped == []
    assert [c[0] for c in a.create_macro_calls()] == ["heal", "Heal "]


@pytest.mark.parametrize("mode", ["nil", "error"])
def test_load_createmacro_failure_is_reported_not_created_and_the_load_continues(mode):
    """[RED] [L2,D9] CreateMacro answering nil or raising leaves that macro "failed" (text
    `not created`); the rest still load."""
    a = boot(saved=alice([m("P"), m("Q"), m("R")]))
    (a.set_create_macro_fails if mode == "nil" else a.set_create_macro_errors)("Q")
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 2 and skipped == [{"name": "Q", "reason": "failed"}]
    assert [c[0] for c in a.create_macro_calls()] == ["P", "Q", "R"]
    assert a.chat_lines() == ["Ironledger_Loadouts: created 2 macros. Skipped Q (not created)."]


def test_load_preserves_name_icon_and_body_verbatim():
    """[RED] [L2] Awkward bodies (newlines, quotes, colour escapes, backslash, 255 chars) and both
    icon shapes go to CreateMacro exactly as captured."""
    body = 'line1\n/cast "Fireball"\n|cffff0000x|r \\ end'
    long = "x" * 255
    a = boot(saved=alice([m("One", 134400, body), m("Two", "INV_Misc_QuestionMark", long)]))
    a.loadouts_load(BETA, f"{REALM}.Alice")
    assert a.create_macro_calls() == [("One", 134400, body, True),
                                      ("Two", "INV_Misc_QuestionMark", long, True)]


def test_load_of_an_empty_set_creates_nothing_and_says_zero():
    """[RED] [L2,L3] A set with no macros is a valid pick: nothing created, one line saying 0."""
    a = boot(saved=alice([]))
    created, skipped = a.loadouts_load(BETA, f"{REALM}.Alice")
    assert created == 0 and skipped == []
    assert a.create_macro_calls() == []
    assert a.chat_lines() == ["Ironledger_Loadouts: created 0 macros."]


def test_load_refuses_entirely_in_combat():
    """[RED] [L1,L3] Under InCombatLockdown the load creates nothing and the one chat line says it
    cannot load in combat (and does not claim creation)."""
    a = boot(saved=alice([m("A"), m("B")]))
    a.set_in_combat(True)
    a.loadouts_load(BETA, f"{REALM}.Alice")
    assert a.create_macro_calls() == []
    lines = a.chat_lines()
    assert len(lines) == 1 and "combat" in lines[0].lower() and "created" not in lines[0].lower()


def test_load_pick_after_combat_starts_is_refused_even_though_the_menu_was_opened_out_of_combat():
    """[RED] [L2,L3] A pick re-checks InCombatLockdown: open the menu out of combat, enter combat, pick."""
    a = boot(saved=alice([m("A")]))
    a.define_macro_frame()
    a.login()
    a.show_macro_frame()
    assert a.open_load_menu() == [f"Alice - {REALM} (1 macro)"]
    a.set_in_combat(True)
    a.pick_menu(f"Alice - {REALM} (1 macro)")
    assert a.create_macro_calls() == []
    assert all("created" not in line.lower() for line in a.chat_lines())


def test_load_second_pick_is_idempotent_and_the_new_macros_recapture_without_looping():
    """[RED] [L2,L3] The creates fire UPDATE_MACROS: the debounced recapture puts the new macros in
    this character's set and does not create anything again; a second pick creates 0 and the source
    set is byte-identical."""
    a = boot(saved=alice([m("A", 1, "a"), m("B", 2, "b")]))
    a.define_macro_frame()
    a.login()
    a.flush_timers()
    a.show_macro_frame()
    source_before = a.loadouts_set(BETA, REALM, "Alice")
    a.open_load_menu()
    a.pick_menu(f"Alice - {REALM} (2 macros)")
    a.flush_timers()
    assert len(a.create_macro_calls()) == 2
    assert names(a.loadouts_set(BETA)["macros"]) == ["A", "B"]
    a.open_load_menu()
    a.pick_menu(f"Alice - {REALM} (2 macros)")
    a.flush_timers()
    assert len(a.create_macro_calls()) == 2
    assert a.chat_lines()[-1] == ("Ironledger_Loadouts: created 0 macros. Skipped A (already present)."
                                  " Skipped B (already present).")
    assert a.loadouts_set(BETA, REALM, "Alice") == source_before
