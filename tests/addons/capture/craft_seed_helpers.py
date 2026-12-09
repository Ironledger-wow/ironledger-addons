"""Game-keyed seed helpers for the ADR 0349 craft specs (harness addition H6).

`tests/conftest.py`'s `_Seed.craft_spell` / `.craft` / `.character_recipe` bind the hermetic
default game (the Forever beta, `tests.suite_defaults.GAME`) and cannot name another. ADR 0349 is about the two games
disagreeing, so every helper here takes the game explicitly. They write through a plain
`sqlite3` connection (the `db` fixture) and never commit: callers `conn.commit()` before a
subject that opens its own connection reads.
"""
from __future__ import annotations

ERA = "wow_classic_era"
BETA = "wow_classic_beta"


def craft_spell(conn, game, spell_id, product_id, product_qty, reagents=(), *,
                name=None, source="client", scan_ts=None):
    """A `craft_spell` row plus its `craft_spell_reagent` children (`reagents` is an ordered
    sequence of `(item_id, qty)`, numbered from 1)."""
    conn.execute(
        "INSERT OR REPLACE INTO craft_spell(game, spell_id, product_id, product_qty, name, "
        "source, scan_ts) VALUES(?,?,?,?,?,?,?)",
        (game, spell_id, product_id, product_qty, name, source, scan_ts))
    conn.execute("DELETE FROM craft_spell_reagent WHERE game=? AND spell_id=?",
                 (game, spell_id))
    for seq, (item_id, qty) in enumerate(reagents, start=1):
        conn.execute(
            "INSERT INTO craft_spell_reagent(game, spell_id, seq, item_id, qty) "
            "VALUES(?,?,?,?,?)", (game, spell_id, seq, item_id, qty))


def recipe(conn, game, realm, name, profession, recipe_name, product_item_id, spell_id, *,
           scan_ts=500):
    """A `character_recipe` row; `spell_id=None` models a row with no captured spell id."""
    conn.execute(
        "INSERT OR REPLACE INTO character_recipe(game, realm, name, profession, recipe_name, "
        "product_item_id, recipe_spell_id, scan_ts) VALUES(?,?,?,?,?,?,?,?)",
        (game, realm, name, profession, recipe_name, product_item_id, spell_id, scan_ts))


def create_bucket(conn, game, realm, name, scan_ts, item_id, qty, *, source="create"):
    """A `character_loot` bucket (`source='create'` is the client's "You create:" line)."""
    conn.execute(
        "INSERT OR REPLACE INTO character_loot(game, realm, name, scan_ts, item_id, source, "
        "qty) VALUES(?,?,?,?,?,?,?)", (game, realm, name, scan_ts, item_id, source, qty))


def craft_row(conn, game, realm, name, scan_ts, profession, product_id, product_qty,
              spell_id, *, provenance="live", reagents=()):
    """A `character_craft` row (+ `character_craft_reagent` children from `(item_id, qty)`
    pairs). `provenance` is only written when it is not the default, so a spec that never
    cares about the column does not depend on it existing."""
    cols = ["game", "realm", "name", "scan_ts", "profession", "product_id", "product_qty",
            "spell_id"]
    vals = [game, realm, name, scan_ts, profession, product_id, product_qty, spell_id]
    if provenance != "live":
        cols.append("provenance")
        vals.append(provenance)
    conn.execute(
        f"INSERT INTO character_craft({', '.join(cols)}) "
        f"VALUES({', '.join('?' for _ in cols)})", vals)
    for seq, (item_id, qty) in enumerate(reagents, start=1):
        conn.execute(
            "INSERT INTO character_craft_reagent(game, realm, name, scan_ts, seq, item_id, "
            "qty) VALUES(?,?,?,?,?,?,?)", (game, realm, name, scan_ts, seq, item_id, qty))
