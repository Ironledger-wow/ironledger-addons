"""RED phase (red-phase, ADR 0139) authoring ADR 0353 D4/R6 -- the ingest stores the
addon's `unavailable` report on the `character` row.

Ratified interface:
  * `character.capture_unavailable TEXT` (nullable, no default) in `backend/ironledger/db/schema.sql`;
    `ensure_schema` adds it to a legacy table and reports `"character.capture_unavailable"`
    in the `added` list (the `race` precedent, ADR 0339).
  * `backend/ironledger/ingest/capture/skills.py::to_rows` character tuple gains `capture_unavailable` at index 12
    (after `race` at 11); `ts` moves to index 13. Value: `None` when the entry has no
    `unavailable` key or it is not a table; otherwise
    `json.dumps({k: sorted(set(values))}, sort_keys=True)` (default separators); an empty
    table stores `'{}'`. Accepts the parser's dict-typed arrays `{1: ..}` or a list; drops
    non-string entries and non-list values; never raises.
  * `main()` upserts it under the SAME latest-wins `last_seen_ts` guard as the rest of the
    profile; a fresher entry with no key stores NULL (the client-stamp rule). The summary
    JSON gains `characters_capture_unavailable` (count of non-empty sets); never an `errors`
    entry, never `ok: false`, exit 0.

None of this exists yet: the column is absent (`no such column` / missing key), `to_rows`
emits a 13-tuple, and the summary has no count -- every [RED] test fails for that reason.
Hermetic (ADR 0062): schema-backed temp DBs (the autouse conftest fixture), no real `data/`.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

import ironledger.ingest.capture.skills as ingest_skills
from ironledger.ingest.capture.savedvars import parse_file
from ironledger.ingest.capture.skills import to_rows
from ironledger.store.paths import SCHEMA_PATH, db_path
from tests.suite_defaults import GAME, REALM
from tests.wow_addon_harness import load_addon


IDX_CAPTURE_UNAVAILABLE = 12
IDX_TS = 13


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_PATH.read_text())
    return conn


def _char(name="Eagerbeaver", unavailable=None, ts=1749760000, **extra):
    c = {"realm": REALM, "name": name, "faction": "Alliance", "level": 42,
         "class": "MAGE", "ts": ts, "skills": {}}
    if unavailable is not None:
        c["unavailable"] = unavailable
    c.update(extra)
    return c


def _lua_array(indent, names):
    pad = "\t" * indent
    return "".join(f'{pad}"{n}",\n' for n in names)


def _sv(chars_text, version=65):
    return f'Ironledger_CaptureDB = {{\n\t["v"] = {version},\n\t["chars"] = {{\n{chars_text}\t}},\n}}\n'


def _char_text(name, ts, unavailable):
    """`unavailable`: None (no key) or {facet: [names]} (an empty dict writes `{ }`)."""
    out = [f'\t\t["{REALM}.{name}"] = {{\n',
           f'\t\t\t["realm"] = "{REALM}",\n', f'\t\t\t["name"] = "{name}",\n',
           '\t\t\t["faction"] = "Alliance",\n', '\t\t\t["level"] = 42,\n',
           f'\t\t\t["ts"] = {ts},\n']
    if unavailable is not None:
        out.append('\t\t\t["unavailable"] = {\n')
        for facet, names in unavailable.items():
            out.append(f'\t\t\t\t["{facet}"] = {{\n')
            out.append(_lua_array(5, names))
            out.append("\t\t\t\t},\n")
        out.append("\t\t\t},\n")
    out.append('\t\t\t["skills"] = {\n\t\t\t},\n\t\t},\n')
    return "".join(out)


def _write(tmp_path, text, name="Ironledger_Capture.lua"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _ingest(path, game=GAME):
    ingest_skills.main(["--path", str(path), "--game", game])


def _stored(name="Eagerbeaver", game=GAME):
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT capture_unavailable FROM character WHERE game=? AND realm=? AND name=?",
            (game, REALM, name)).fetchone()
    finally:
        conn.close()
    return None if row is None else row["capture_unavailable"]


# ═══ I1 -- schema ═════════════════════════════════════════════════════════════════
def test_character_table_has_a_nullable_text_capture_unavailable_column():
    conn = _conn()
    cols = {r["name"]: (r["type"], r["notnull"], r["dflt_value"])
            for r in conn.execute("PRAGMA table_info(character)")}
    assert cols.get("capture_unavailable") == ("TEXT", 0, None)


# ═══ I2 -- ensure_schema migrates a legacy table ═══════════════════════════════════
# Frozen from the CURRENT (pre-0353) `character` DDL: must not be built from SCHEMA_PATH,
# which will declare the column once green lands (the race precedent).
_LEGACY_CHARACTER_DDL = f"""
CREATE TABLE character (
    game TEXT NOT NULL DEFAULT '{GAME}',
    realm         TEXT    NOT NULL,
    name          TEXT    NOT NULL,
    faction       TEXT,
    level         INTEGER,
    class         TEXT,
    guid          TEXT,
    last_seen_ts  INTEGER,
    client_project INTEGER,
    client_version TEXT,
    client_build   TEXT,
    client_toc     INTEGER,
    realm_id       INTEGER,
    race           TEXT,
    PRIMARY KEY (game, realm, name)
);
"""


def test_ensure_schema_adds_the_column_to_a_legacy_table_and_is_idempotent():
    from ironledger.store.schema import ensure_schema

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_LEGACY_CHARACTER_DDL)
    conn.execute("INSERT INTO character(game, realm, name, last_seen_ts) VALUES(?,?,?,?)",
                 (GAME, REALM, "Legacybeaver", 1000))
    conn.commit()

    added = ensure_schema(conn)
    assert "character.capture_unavailable" in added, added
    row = conn.execute("SELECT capture_unavailable FROM character WHERE name='Legacybeaver'"
                       ).fetchone()
    assert row["capture_unavailable"] is None, "a legacy row must never get a fabricated report"
    assert "character.capture_unavailable" not in ensure_schema(conn)


# ═══ I3-I8 -- to_rows ══════════════════════════════════════════════════════════════
def test_to_rows_places_the_report_at_index_12_and_ts_at_13():
    rows, _ = to_rows({"k": _char(unavailable={"talents": {1: "GetNumTalentTabs",
                                                           2: "GetTalentInfo"}})})
    row = rows[0]
    assert len(row) == 14
    assert row[IDX_CAPTURE_UNAVAILABLE] == '{"talents": ["GetNumTalentTabs", "GetTalentInfo"]}'
    assert row[IDX_TS] == 1749760000


def test_to_rows_absent_key_is_none():
    rows, _ = to_rows({"k": _char()})
    assert len(rows[0]) == 14
    assert rows[0][IDX_CAPTURE_UNAVAILABLE] is None


@pytest.mark.parametrize("empty", [{}, []], ids=["empty-dict", "empty-list"])
def test_to_rows_an_empty_table_is_the_string_empty_object(empty):
    rows, _ = to_rows({"k": _char(unavailable=empty)})
    assert rows[0][IDX_CAPTURE_UNAVAILABLE] == "{}"


def test_to_rows_sorts_keys_and_values_and_deduplicates():
    rows, _ = to_rows({"k": _char(unavailable={
        "spellLearns": {1: "event:LEARNED_SPELL_IN_TAB"},
        "consumables": {1: "GetItemSpell", 2: "CombatLogGetCurrentEventInfo",
                        3: "GetItemInfo", 4: "GetItemSpell"},
        "crafts": {1: "b", 2: "a"},
    })})
    assert rows[0][IDX_CAPTURE_UNAVAILABLE] == (
        '{"consumables": ["CombatLogGetCurrentEventInfo", "GetItemInfo", "GetItemSpell"], '
        '"crafts": ["a", "b"], "spellLearns": ["event:LEARNED_SPELL_IN_TAB"]}')


def test_to_rows_accepts_list_typed_values():
    rows, _ = to_rows({"k": _char(unavailable={"talents": ["GetTalentInfo", "GetNumTalentTabs"]})})
    assert rows[0][IDX_CAPTURE_UNAVAILABLE] == '{"talents": ["GetNumTalentTabs", "GetTalentInfo"]}'


@pytest.mark.parametrize("junk", ["a string", 12, 3.5, True], ids=["str", "int", "float", "bool"])
def test_to_rows_a_non_table_report_is_none_and_never_raises(junk):
    rows, _ = to_rows({"k": _char(unavailable=junk)})
    assert rows[0][IDX_CAPTURE_UNAVAILABLE] is None


def test_to_rows_drops_non_list_facet_values_and_non_string_entries():
    rows, _ = to_rows({"k": _char(unavailable={
        "talents": "GetNumTalentTabs",
        "crafts": {1: "GetTradeSkillLine", 2: 7, 3: True, 4: {"x": 1}},
        "pvpStanding": 5,
    })})
    stored = json.loads(rows[0][IDX_CAPTURE_UNAVAILABLE])
    assert stored.get("crafts") == ["GetTradeSkillLine"]
    assert "talents" not in stored and "pvpStanding" not in stored


# ═══ I9 -- the parser's own shapes round-trip ═══════════════════════════════════════
def test_parse_file_round_trip_of_empty_and_populated_reports(tmp_path):
    text = _sv(_char_text("Emptyone", 100, {}) + _char_text("Popped", 200, {
        "questlog": ["GetNumQuestLogEntries", "GetQuestLogTitle"]}) + _char_text("Nokey", 300, None))
    _, chars = parse_file(_write(tmp_path, text))
    rows, _ = to_rows(chars)
    by_name = {r[1]: r[IDX_CAPTURE_UNAVAILABLE] for r in rows}
    assert by_name["Emptyone"] == "{}"
    assert by_name["Popped"] == '{"questlog": ["GetNumQuestLogEntries", "GetQuestLogTitle"]}'
    assert by_name["Nokey"] is None


# ═══ I10 -- main stores NULL / '{}' / JSON per character in one file ════════════════
def test_main_stores_null_empty_and_populated_per_character(tmp_path, capsys):
    text = _sv(_char_text("Nokey", 100, None)
               + _char_text("Emptyone", 100, {})
               + _char_text("Popped", 100, {"talents": ["GetTalentInfo", "GetNumTalentTabs"]}))
    _ingest(_write(tmp_path, text))
    assert _stored("Nokey") is None
    assert _stored("Emptyone") == "{}"
    assert _stored("Popped") == '{"talents": ["GetNumTalentTabs", "GetTalentInfo"]}'
    summary = json.loads(capsys.readouterr().out)
    assert summary["characters_capture_unavailable"] == 1


# ═══ I11/I12 -- the REAL addon output through the real ingest ═══════════════════════
def _addon_file(tmp_path, client):
    a = load_addon(client=client)
    a.set_time(5000)
    a.set_money(321)
    a.fire("PLAYER_MONEY")
    a.flush_timers()
    return a, _write(tmp_path, a.saved_variables_text())


def test_real_forever_addon_output_ingests_to_the_exact_report(tmp_path, capsys):
    a, f = _addon_file(tmp_path, "forever")
    report = a.unavailable()
    assert report, "precondition: the Forever addon reports facets"
    _ingest(f)
    expected = json.dumps({k: sorted(set(v)) for k, v in report.items()}, sort_keys=True)
    assert _stored("Bob") == expected
    summary = json.loads(capsys.readouterr().out)
    assert summary["characters_capture_unavailable"] == 1
    assert not summary.get("errors")
    assert summary.get("ok") is not False


# ═══ I13-I17 -- latest-wins, idempotence, game isolation ═════════════════════════════
def test_a_stale_reingest_does_not_regress_the_report(tmp_path):
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 2000, {"talents": ["A"]})), "new.lua"))
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 1000, {"crafts": ["B"]})), "old.lua"))
    assert _stored() == '{"talents": ["A"]}'


def test_a_fresher_entry_without_the_key_blanks_the_stored_report(tmp_path):
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 1000, {"talents": ["A"]})), "a.lua"))
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 2000, None)), "b.lua"))
    assert _stored() is None


def test_reingesting_the_same_file_is_idempotent(tmp_path):
    f = _write(tmp_path, _sv(_char_text("Eagerbeaver", 1000, {"talents": ["A", "B"]})))
    _ingest(f)
    _ingest(f)
    conn = sqlite3.connect(db_path())
    rows = conn.execute("SELECT capture_unavailable FROM character WHERE name='Eagerbeaver'"
                        ).fetchall()
    assert rows == [('{"talents": ["A", "B"]}',)]


def test_a_relog_that_shrinks_the_set_is_latest_wins(tmp_path):
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 1000,
                                            {"talents": ["A"], "crafts": ["B"]})), "a.lua"))
    _ingest(_write(tmp_path, _sv(_char_text("Eagerbeaver", 2000, {})), "b.lua"))
    assert _stored() == "{}"
