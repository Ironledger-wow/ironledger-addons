"""Ironledger_Professions stands alone (#74, this repository's ADR 0010 D6, with the window ADR
0010 keeps: Ironledger ADRs 0639 D6 and 0688).

The addon works as it is unzipped: its toc requires no other addon, it reads neither
Ironledger_Market nor Ironledger_Capture, `RouteData.lua` is gone, and nothing it says is a price.
Its window, slash command and minimap button are kept.
"""
from __future__ import annotations

import re

from tests import REPO_ROOT
from tests.addons.professions.support import (
    ADDON_DIR, LUA, TOC, boot, everything_said, frame, is_shown, routes_lua, select, show,
)
from tests.lua_copy import lua_strings

GITIGNORE = REPO_ROOT / ".gitignore"
PRICE_WORDS = re.compile(r"\b(cost|costs|price|prices|priced|auction|auctions|disenchant|"
                         r"vendor|vendors|buyout|AH|DE)\b", re.IGNORECASE)
# a coin amount ("1g 50s", "75c"); only the trainer's own fee may show one (D3.3)
COIN = re.compile(r"\b\d+\s*[gsc]\b|\[coin:")


def _toc_lines():
    return [ln.strip() for ln in TOC.read_text().splitlines() if ln.strip()]


def _toc_files():
    return [ln for ln in _toc_lines() if not ln.startswith("#")]


# ── the toc (D6) ───────────────────────────────────────────────────────────────────────────
def test_the_toc_requires_no_other_addon():
    for ln in _toc_lines():
        assert not ln.startswith(("## RequiredDeps", "## Dependencies", "## Dep")), ln


def test_the_toc_lists_the_libraries_the_routes_and_the_addon_in_order():
    assert _toc_files() == [
        "Libs\\LibStub\\LibStub.lua",
        "Libs\\LibMinimapButton-1.0\\LibMinimapButton-1.0.lua",
        "Libs\\LibCharacterState-1.0\\LibCharacterState-1.0.lua",
        "Routes.lua",
        "Ironledger_Professions.lua",
    ]
    for f in _toc_files():
        assert ADDON_DIR.joinpath(*f.split("\\")).is_file(), f


def test_the_toc_saves_only_its_own_table_and_its_notes_name_no_price():
    lines = _toc_lines()
    assert "## SavedVariables: Ironledger_ProfessionsDB" in lines
    notes = [ln for ln in lines if ln.startswith("## Notes:")]
    assert len(notes) == 1
    assert not PRICE_WORDS.search(notes[0]) and "scan" not in notes[0].lower(), notes[0]


def test_route_data_is_gone_from_the_toc_the_disk_and_gitignore():
    assert "RouteData.lua" not in TOC.read_text()
    assert not (ADDON_DIR / "RouteData.lua").exists()
    ignored = {ln.strip() for ln in GITIGNORE.read_text().splitlines()}
    assert "addons/Ironledger_Professions/RouteData.lua" not in ignored


# ── the Lua names nothing of the other addons (D6) ─────────────────────────────────────────
def test_the_lua_names_neither_market_nor_capture_and_buys_nothing():
    src = LUA.read_text()
    for name in ("Ironledger_Market", "Ironledger_Capture", "Ironledger_ProfessionsData",
                 "GetListings", "GetScanState", "RouteData"):
        assert name not in src, name
    for token in ("PlaceBid", "StartCommoditiesPurchase", "ConfirmCommoditiesPurchase",
                  "PostItem", "PostCommodity", "BuyoutAuction", "PurchaseItem", "BuyMerchantItem"):
        assert token not in src, token


def test_the_skill_and_the_bags_are_read_through_lib_character_state():
    src = LUA.read_text()
    assert 'LibStub("LibCharacterState-1.0")' in src
    for read in ("SkillRank", "CarriedContainers", "BankContainers", "CountItems"):
        assert read in src, read
    # never a second copy of the rules the library holds
    for raw in ("C_SkillInfo", "C_Container", "Enum.BagIndex", "GetItemCount"):
        assert raw not in src, raw


def test_no_string_the_addon_carries_names_a_price():
    for lit in lua_strings(LUA):
        assert not PRICE_WORDS.search(lit), lit
        assert "GetMoneyString" not in lit


# ── booted alone ───────────────────────────────────────────────────────────────────────────
def test_booted_alone_it_loads_without_market_or_capture():
    a = boot(skills={171: 20})
    assert a.g.Ironledger_Market is None and a.g.Ironledger_Capture is None
    assert a.g.Ironledger_ProfessionsRoutes is not None
    assert a.g.Ironledger_Professions is not None
    assert frame(a) is not None and not is_shown(a)


def test_the_committed_routes_boot_too():
    """Without `routes=`, the toc's own Routes.lua is booted, and every profession it holds is
    offered."""
    from tests.wow_addon_harness import load_addon
    a = load_addon(client="forever", ironledger_professions=True)
    a.login()
    names = [p["name"] for p in (a.g.Ironledger_Professions.Professions() or {}).values()]
    assert names == sorted(names) and len(names) == 8
    assert "Alchemy" in names and "Tailoring" in names


def test_slash_professions_opens_and_closes_the_window():
    a = boot(skills={171: 20})
    assert a.run_slash("/professions")
    assert is_shown(a)
    assert a.run_slash("/professions")
    assert not is_shown(a)


def test_the_minimap_button_toggles_the_window():
    a = boot(skills={171: 20})
    b = a.g.MOCK_FRAME_BY_NAME("Ironledger_ProfessionsMinimapButton")
    assert b is not None
    a.run_script(b, "OnClick", "LeftButton")
    assert is_shown(a)
    a.run_script(b, "OnClick", "LeftButton")
    assert not is_shown(a)


def test_the_window_is_the_titled_portrait_frame_and_its_place_is_saved():
    """Ironledger ADR 0688: a movable PortraitFrameTemplate titled "Ironledger Professions"; a
    drag saves its place account-wide and the next opening uses it."""
    a = boot(skills={171: 20})
    show(a)
    f = frame(a)
    assert "Ironledger Professions" in [str(t) for t in a.lua.eval(
        "function(f) local out = {} for i = 1, #_MOCK_FRAMES do local x = _MOCK_FRAMES[i] "
        "if rawget(x, '_text') then out[#out + 1] = x._text end end return out end")(f).values()]
    a.lua.execute("Ironledger_ProfessionsFrame:ClearAllPoints() "
                  "Ironledger_ProfessionsFrame:SetPoint('TOPLEFT', UIParent, 'TOPLEFT', 40, -60)")
    a.run_script(f, "OnDragStop")
    point = a.g.Ironledger_ProfessionsDB.point
    assert (point.point, point.relPoint, point.x, point.y) == ("TOPLEFT", "TOPLEFT", 40, -60)


def test_registers_its_own_events_and_nothing_else():
    """Section 6: the skill and recipe events, the bags, the bank and the login (ADDON_LOADED,
    for its saved variables, is let go once it has fired). Nothing of the auction house or of
    another addon."""
    a = boot(skills={171: 20})
    got = set(a.lua.eval("""function()
        local out = {}
        for i = 1, #_MOCK_FRAMES do
            for e, on in pairs(_MOCK_FRAMES[i]._events or {}) do
                if on == true then out[#out + 1] = e end
            end
        end
        return out end""")().values())
    assert got == {"PLAYER_LOGIN", "SKILL_LINES_CHANGED", "NEW_RECIPE_LEARNED",
                   "LEARNED_SPELL_IN_SKILL_LINE", "BAG_UPDATE_DELAYED", "BANKFRAME_OPENED",
                   "BANKFRAME_CLOSED", "PLAYERBANKSLOTS_CHANGED", "BANK_TABS_CHANGED"}


# ── nothing it says is a price (D5.3) ──────────────────────────────────────────────────────
def test_nothing_the_window_says_is_a_price_except_the_trainers_fee():
    a = boot(skills={171: 1, 197: 1}, bags={2447: 4})
    a.run_slash("/professions")
    said = []
    for p in ("Alchemy", "Tailoring"):
        select(a, p)
        said += everything_said(a)
    assert any("Trainer, skill" in s for s in said)
    for s in said:
        assert not PRICE_WORDS.search(s), s
        if not s.startswith("Trainer, skill"):
            assert not COIN.search(s), s


def test_every_string_is_drawable_by_the_clients_font_and_names_escape_their_pipes():
    """Ironledger ADR 0639: the client's fonts carry ASCII only; a name with a pipe prints it
    literally (`||`)."""
    def hostile(d):
        d["items"][2447]["name"] = "Pea|cffff0000bloom|r"
        d["spells"][101]["name"] = "Minor|nPotion"
    a = boot(routes_lua(mutate=hostile), skills={171: 1}, bags={2447: 4})
    a.run_slash("/professions")
    said = everything_said(a)
    for s in said:
        assert re.sub(r"\|T[^|]*\|t", "", s).isascii(), s
        assert "—" not in s, s
    joined = "\n".join(said)
    assert "Pea||cffff0000bloom||r" in joined and "Minor||nPotion" in joined
