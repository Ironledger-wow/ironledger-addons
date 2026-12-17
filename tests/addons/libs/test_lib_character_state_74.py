"""Specs for LibCharacterState-1.0 (issue #74, this repository's ADR 0010): the one shared
library that reads the character's skill lines and the item counts of its bags and bank, used
by Ironledger_Capture and, after ADR 0010, Ironledger_Professions, so the rules are written once.

The rules are Capture's, moved: the skill walk of Ironledger ADR 0331 D3 (collapsed headers
expanded bottom-up, child lines skipped), the carried and bank container sets of Ironledger ADR
0333 D2/D3, and the summed stack count of Ironledger ADR 0036. The library is booted the way the
game boots it, through Ironledger_Capture's toc, and read through LibStub.
"""
from __future__ import annotations

from tests import REPO_ROOT
from tests.wow_addon_harness import _to_py, load_addon

MAJOR = "LibCharacterState-1.0"
LIB_SRC = REPO_ROOT / "addons" / "Libs" / MAJOR / f"{MAJOR}.lua"
CT_TOC = REPO_ROOT / "addons" / "Ironledger_Capture" / "Ironledger_Capture.toc"
TOC_LINE = "Libs\\LibCharacterState-1.0\\LibCharacterState-1.0.lua"


def _boot(**kw):
    a = load_addon(client="forever", **kw)
    assert a.lib(MAJOR) is not None, f"LibStub('{MAJOR}') is not registered"
    return a


def _call(a, method: str, *args):
    """`LibStub(MAJOR):<method>(...)` in the live runtime, converted to Python."""
    fn = a.lua.eval("function(m, ...) local lib = LibStub('%s') return lib[m](lib, ...) end" % MAJOR)
    return _to_py(fn(method, *args))


def _rows(result):
    return [result[k] for k in sorted(result)]


# ── the library and its toc line ───────────────────────────────────────────────────────
def test_library_file_exists_and_registers_through_libstub():
    assert LIB_SRC.is_file()
    a = _boot()
    assert int(a.lib_minor(MAJOR)) >= 1


def test_capture_toc_lists_the_library_after_libstub_and_before_the_addon():
    files = [ln.strip() for ln in CT_TOC.read_text().splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert files.count(TOC_LINE) == 1
    i = files.index(TOC_LINE)
    assert i > files.index("Libs\\LibStub\\LibStub.lua")
    assert i < files.index("Ironledger_Capture.lua")


# ── SkillLines / SkillRank (Ironledger ADR 0331 D3) ────────────────────────────────────
def _stage_skills(a, collapsed=False):
    a.set_modern_skill_line(7, "Class Skills", is_header=True, is_collapsed=collapsed)
    a.set_modern_skill_line(574, "Balance", rank=1, max_rank=1, category_id=7)
    a.set_modern_skill_line(11, "Professions", is_header=True, is_collapsed=collapsed)
    a.set_modern_skill_line(171, "Alchemy", rank=9, max_rank=75, category_id=11)
    a.set_modern_skill_line(2937, "Alchemy", rank=40, max_rank=75, category_id=11,
                            parent_skill_line_id=171)
    a.set_modern_skill_line(9, "Secondary Skills", is_header=True, is_collapsed=collapsed)
    a.set_modern_skill_line(185, "Cooking", rank=None, max_rank=None, category_id=9)
    a.set_modern_skill_line(6, "Weapon Skills", is_header=True, is_collapsed=collapsed)
    a.set_modern_skill_line(136, "Staves", rank=21, max_rank=30, category_id=6)


EXPECTED_LINES = [
    {"id": 171, "name": "Alchemy", "rank": 9, "max": 75, "category": 11},
    {"id": 185, "name": "Cooking", "rank": 0, "max": 0, "category": 9},
    {"id": 136, "name": "Staves", "rank": 21, "max": 30, "category": 6},
]


def test_skill_lines_are_the_top_level_profession_secondary_and_weapon_rows():
    a = _boot()
    _stage_skills(a)
    assert _rows(_call(a, "SkillLines")) == EXPECTED_LINES


def test_skill_lines_expand_collapsed_headers_first():
    a = _boot()
    _stage_skills(a, collapsed=True)
    assert _rows(_call(a, "SkillLines")) == EXPECTED_LINES


def test_skill_lines_skip_the_child_line():
    a = _boot()
    _stage_skills(a)
    ids = [row["id"] for row in _rows(_call(a, "SkillLines"))]
    assert 2937 not in ids
    assert _call(a, "SkillRank", 171) == 9   # the parent's rank, never the child's 40


def test_skill_rank_by_id_and_nil_when_absent():
    a = _boot()
    _stage_skills(a)
    assert _call(a, "SkillRank", 136) == 21
    assert _call(a, "SkillRank", 185) == 0
    assert _call(a, "SkillRank", 333) is None
    assert _call(a, "SkillRank", None) is None


def test_skill_lines_empty_api_is_an_empty_list():
    a = _boot()
    assert _call(a, "SkillLines") == {}


def test_absent_skill_api_answers_nil():
    a = _boot(absent_api=("C_SkillInfo",))
    assert _call(a, "SkillLines") is None
    assert _call(a, "SkillRank", 171) is None


# ── containers (Ironledger ADR 0333 D2/D3) ─────────────────────────────────────────────
def test_carried_containers_are_zero_through_the_equipped_bag_slots():
    a = _boot()
    a.g.MOCK_SET_NUM_EQUIPPED_BAG_SLOTS(5)
    assert _rows(_call(a, "CarriedContainers")) == [0, 1, 2, 3, 4, 5]
    a.g.MOCK_SET_NUM_EQUIPPED_BAG_SLOTS(4)
    assert _rows(_call(a, "CarriedContainers")) == [0, 1, 2, 3, 4]


def test_bank_containers_are_the_character_bank_tabs_sorted():
    a = _boot()
    a.g.MOCK_SET_BAG_INDEX_ENUM(a.lua.table_from({
        "CharacterBankTab_3": 8, "AccountBankTab_1": 15, "Keyring": -1,
        "CharacterBankTab_1": 6, "Characterbanktab": -2, "Backpack": 0,
        "CharacterBankTab_2": 7, "AccountBankTab_2": 16, "ReagentBag": 5,
    }))
    assert _rows(_call(a, "BankContainers")) == [6, 7, 8]


def test_bank_containers_on_the_forever_profile():
    a = _boot()
    assert _rows(_call(a, "BankContainers")) == list(range(6, 15))


# ── CountItems (Ironledger ADR 0036) ───────────────────────────────────────────────────
def test_count_items_sums_stacks_across_containers():
    a = _boot()
    a.set_bag_item(0, 1, 2589, 20)
    a.set_bag_item(0, 2, 2589, 7)
    a.set_bag_item(1, 3, 2592, 4)
    a.set_bag_item(6, 1, 2589, 13)
    a.set_bag_item(6, 2, 4306, 1)
    a.set_bag_item(2, 1, 9999, 5)   # in a container not asked for
    containers = a.lua.table_from([0, 1, 6])
    assert _call(a, "CountItems", containers) == {2589: 40, 2592: 4, 4306: 1}


def test_count_items_of_empty_containers_is_empty():
    a = _boot()
    assert _call(a, "CountItems", a.lua.table_from([0, 1])) == {}
