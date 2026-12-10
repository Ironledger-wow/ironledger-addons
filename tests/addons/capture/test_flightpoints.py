"""Host-side specs for the Ironledger_Capture ``["flightpoints"]`` known-flight-point
capture (ADRs 0127 / 0110).

RED phase (test-designer, ADR 0089): the feature does not exist yet. These drive the
**real, unmodified** addon through the mock WoW client (`wow_addon_harness`) and assert
on what it writes to ``Ironledger_CaptureDB``.

SCOPE RE-CUT (ADR 0158): ADR 0127 originally bundled TWO captures — known flight points
AND taxi spend. The taxi-spend half is now CANONICAL to Journalator (``journal_taxi`` /
``backend/ironledger/ingest_taxi.py``, ADR 0158), so it is RETIRED here and MUST NOT be built. Only the
addon-only flight-points-known snapshot survives — that is all these specs cover.

DATA-SHAPE REFINEMENT (see the agent return note): the ADR keyed flight points by
positional ``node_index`` with a wholesale ``INSERT OR REPLACE``. That is wrong: the taxi
API (``NumTaxiNodes()``/``TaxiNodeName(i)``/``TaxiNodeGetType(i)``) only exposes the nodes
for the character's CURRENT continent while the map is open, and indices are per-open and
unstable. Wholesale-replace-by-index would wipe other continents' known nodes on every
open. The correct model is to ACCUMULATE by node NAME. So under ADR 0127 the addon:

  * bumps ``SCHEMA_VERSION`` 32 → 33;
  * keeps a latest-wins MAP keyed by node name — ``["flightpoints"] = {ts=<time of last
    open>, nodes={ [nodeName] = {type=<TaxiNodeGetType>, ts=<time seen>} }}`` — that is
    MERGED (never cleared) on each ``TAXIMAP_OPENED``;
  * on ``TAXIMAP_OPENED`` iterates ``1..NumTaxiNodes()``, reading ``TaxiNodeName(i)`` +
    ``TaxiNodeGetType(i)``, and sets ``nodes[name] = {type=type, ts=time()}`` — ACCUMULATING
    across continents (a Kalimdor open does not drop known Eastern Kingdoms nodes);
  * treats a zero-node open (map closed / ``NumTaxiNodes()`` == 0) as a harmless no-op that
    never clears the accumulated set.

Every spec reds for the right reason: today the addon has no TAXIMAP_OPENED handler (and
does not register the event), so ``taximap_opened()`` is a client-faithful no-op — nothing
is written, ``flightpoints()`` stays None, and the version stays 32.
"""
from __future__ import annotations

from tests.suite_defaults import GAME, REALM
from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

# A Kalimdor node set and a DISJOINT Eastern Kingdoms set (different continents — the taxi
# API only exposes one continent's nodes per open, which is why the addon must accumulate).
KALIMDOR = [
    {"name": "Orgrimmar", "type": "CURRENT"},        # where the character stands
    {"name": "The Crossroads", "type": "REACHABLE"},  # directly flyable / known
    {"name": "Thunder Bluff", "type": "NONE"},        # multi-hop-only waypoint
]
EASTERN_KINGDOMS = [
    {"name": "Stormwind", "type": "REACHABLE"},
    {"name": "Ironforge", "type": "NONE"},
]


def _nodes(fp: dict | None) -> dict:
    """The accumulated node MAP (keyed by node name) from a ``["flightpoints"]`` section."""
    assert fp is not None, "the addon has not written a ['flightpoints'] section"
    nodes = fp.get("nodes")
    assert isinstance(nodes, dict), "['flightpoints'] must carry a nodes map"
    return nodes


# ── schema version ────────────────────────────────────────────────────────────
def test_schema_version_is_36():
    """ADR 0129 (mailReceived facet) bumped SCHEMA_VERSION 33 → 34; ADR 0115 (respec
    history) advanced it to 35; ADR 0123 (guild membership + roster) advances it
    further, 35 → 36. A TAXIMAP_OPENED with nodes runs entry() → writes the DB, so
    the top-level ["v"] is observable; bumped by each new facet's green phase
    alongside the sibling pins."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()
    assert a.db().get("v") == SCHEMA_VERSION


# ── single open: every node recorded with name + type ─────────────────────────
def test_single_open_records_every_node_with_name_and_type():
    """One TAXIMAP_OPENED records EVERY visible node keyed by its name, each carrying its
    TaxiNodeGetType type. Reds now: no handler, so flightpoints() is None."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()
    nodes = _nodes(a.flightpoints())
    assert set(nodes) == {"Orgrimmar", "The Crossroads", "Thunder Bluff"}
    assert nodes["Orgrimmar"]["type"] == "CURRENT"
    assert nodes["The Crossroads"]["type"] == "REACHABLE"
    assert nodes["Thunder Bluff"]["type"] == "NONE"


def test_node_types_round_trip_reachable_current_none():
    """All three node types round-trip into the stored ``type`` verbatim (the value the UI /
    ingest reads to tell CURRENT / REACHABLE / NONE apart)."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()
    nodes = _nodes(a.flightpoints())
    assert sorted(n["type"] for n in nodes.values()) == ["CURRENT", "NONE", "REACHABLE"]


def test_open_stamps_node_ts_from_time_of_open():
    """Each node's ``ts`` is stamped from ``time()`` at the open — the 'when seen' the ingest
    lands as ``scan_ts``."""
    a = load_addon()
    a.set_time(1749760000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()
    nodes = _nodes(a.flightpoints())
    assert all(n["ts"] == 1749760000 for n in nodes.values())


# ── accumulation across continents (the key correctness test) ────────────────
def test_accumulates_across_continents_never_wholesale_replaces():
    """The correctness test the node-NAME model exists for: open with a Kalimdor set, then
    open with a DISJOINT Eastern Kingdoms set. The accumulated map must contain BOTH
    continents' nodes — proving the addon merges by name and does NOT wipe the prior
    continent (which a wholesale replace-by-index would do)."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()                                   # Kalimdor continent
    a.set_time(2000)
    a.set_taxi_nodes(EASTERN_KINGDOMS)                   # a DIFFERENT continent's nodes
    a.taximap_opened()
    nodes = _nodes(a.flightpoints())
    assert set(nodes) == {"Orgrimmar", "The Crossroads", "Thunder Bluff",
                          "Stormwind", "Ironforge"}      # BOTH continents retained


def test_reobserving_a_node_updates_type_and_ts_without_dropping_others():
    """Re-observing an already-known node is latest-wins PER NAME: its type/ts update while
    every other accumulated node survives (not a wholesale replace)."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)                           # Orgrimmar seen as CURRENT
    a.taximap_opened()
    # Later, opening the map from The Crossroads: Orgrimmar is now REACHABLE, Crossroads is
    # CURRENT. The character has since learned Ratchet. Thunder Bluff (unseen this open) must
    # remain from the earlier accumulation.
    a.set_time(3000)
    a.set_taxi_nodes([
        {"name": "Orgrimmar", "type": "REACHABLE"},
        {"name": "The Crossroads", "type": "CURRENT"},
        {"name": "Ratchet", "type": "REACHABLE"},
    ])
    a.taximap_opened()
    nodes = _nodes(a.flightpoints())
    assert set(nodes) == {"Orgrimmar", "The Crossroads", "Thunder Bluff", "Ratchet"}
    assert nodes["Orgrimmar"]["type"] == "REACHABLE"     # updated (was CURRENT)
    assert nodes["Orgrimmar"]["ts"] == 3000              # ts advanced to the re-observe
    assert nodes["The Crossroads"]["type"] == "CURRENT"  # updated (was REACHABLE)
    assert nodes["Thunder Bluff"]["type"] == "NONE"      # untouched sibling survives
    assert nodes["Thunder Bluff"]["ts"] == 1000          # its ts NOT advanced


# ── empty / zero-node open is a harmless no-op ────────────────────────────────
def test_empty_open_does_not_clear_accumulated_set():
    """A TAXIMAP_OPENED where ``NumTaxiNodes()`` == 0 (the map-closed read / no visible
    nodes) is a harmless no-op — it must NOT clear the accumulated node set (gotcha)."""
    a = load_addon()
    a.set_time(1000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()                                   # accumulate three nodes
    before = set(_nodes(a.flightpoints()))
    a.set_time(2000)
    a.set_taxi_nodes([])                                 # zero nodes visible
    a.taximap_opened()
    assert set(_nodes(a.flightpoints())) == before       # nothing dropped


# ── cross-pipeline: addon emit → real ingest parser ───────────────────────────
def test_addon_output_feeds_the_real_ingest_parser():
    """The addon's ``["flightpoints"]`` emit shape feeds ``flightpoints_from_chars`` directly
    (addon-logic + ingest pinned together). Lazy import so this test reds with ImportError
    while the module is absent; every other spec reds on the absent handler."""
    from ironledger.ingest.capture.flightpoints import flightpoints_from_chars

    a = load_addon()
    a.set_time(1749760000)
    a.set_taxi_nodes(KALIMDOR)
    a.taximap_opened()

    rows = flightpoints_from_chars(a.db()["chars"], GAME)
    assert len(rows) == 3                                 # one row per accumulated node
    by_name = {r["node_name"]: r for r in rows}
    assert set(by_name) == {"Orgrimmar", "The Crossroads", "Thunder Bluff"}
    org = by_name["Orgrimmar"]
    assert (org["realm"], org["name"]) == (REALM, "Bob")
    assert org["node_type"] == "CURRENT"
    assert org["scan_ts"] == 1749760000
