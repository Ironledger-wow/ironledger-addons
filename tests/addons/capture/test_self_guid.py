"""Host-side specs for the Ironledger_Capture self-character GUID capture (ADRs 0182/0110).

RED PHASE (test-designer, ADR 0089): the feature does not exist yet. ADR 0182 adds ONE
line to the addon's ``entry()`` — ``c["guid"] = UnitGUID("player")`` — so every char record
carries the rename-stable self GUID (of the form ``Player-<realmID>-<hexSerial>``) alongside
the existing realm/name/faction/level/class identity fields. These specs boot the **real,
unmodified** addon through the mock WoW client (``wow_addon_harness``), fire the login
snapshot that runs ``entry()`` (PLAYER_LOGIN → captureSkills → entry), and assert on the
``guid`` the addon writes into ``Ironledger_CaptureDB["chars"][<realm.name>]``.

Every spec reds for the right reason: today ``entry()`` writes realm/name/faction/level/
class/ts but NEVER ``guid`` (Ironledger_Capture.lua ~line 614), so the base char record IS
created on login (the ``name``/``guid`` split below proves the record is populated and only
``guid`` is absent), and ``char()["guid"]`` reads back nil.

The mock already exposes ``UnitGUID("player")`` (the death/kill specs rely on it): the
harness ``load_addon`` seeds a realistic ``Player-<realmID>-<hexSerial>`` GUID and
``Addon.player_guid()`` returns it — so these specs assert against that value directly and
need no injected mock.
"""
from __future__ import annotations

from tests.suite_defaults import REALM, REALM_ID
from tests.wow_addon_harness import load_addon

# The realistic self GUID load_addon seeds for UnitGUID("player") — Player-<realmID>-<hexSerial>.
DEFAULT_GUID = f"Player-{REALM_ID}-0000A"  # the harness's default player


def test_login_snapshot_sets_self_guid():
    """A normal login snapshot (PLAYER_LOGIN → entry()) stamps the char record with the self
    GUID from UnitGUID("player"). Reds now: entry() records identity fields but not guid, so
    the record exists (name present) yet guid reads back None."""
    a = load_addon()
    a.login()
    char = a.char()
    assert char.get("name") == "Bob"             # base record populated (passes now — sanity)
    assert char.get("guid") == a.player_guid()   # RED: guid not captured yet
    assert char.get("guid") == DEFAULT_GUID


def test_self_guid_readable_under_chars_key():
    """The guid lands on the SavedVariables char record keyed by "<realm>.<name>", the exact
    path the ingest reads (a.db()["chars"][f"{REALM}.Bob"]["guid"])."""
    a = load_addon()
    a.login()
    chars = a.db()["chars"]
    assert f"{REALM}.Bob" in chars               # record created on login (sanity)
    assert chars[f"{REALM}.Bob"].get("guid") == DEFAULT_GUID   # RED: guid absent


def test_self_guid_reads_unit_guid_dynamically():
    """The captured guid is read from UnitGUID("player") at capture time, not a constant:
    a character booted with a DIFFERENT realistic GUID (and realm/name) carries exactly that
    value. Reds now: no guid stored regardless of the unit GUID."""
    custom = "Player-5827-00A1B2C3"
    a = load_addon(player_guid=custom, realm="Mankrik", player_name="Wanderer")
    a.login()
    char = a.char("Mankrik", "Wanderer")
    assert char.get("name") == "Wanderer"         # record created (sanity)
    assert char.get("guid") == custom             # RED: guid absent


def test_self_guid_present_and_well_formed_after_login():
    """After a normal login snapshot the guid is present on the char record and has the WoW
    player-GUID shape (Player-<realmID>-<hexSerial>). Reds now: the field is absent (None)."""
    a = load_addon()
    a.login()
    guid = a.char().get("guid")
    assert guid is not None                        # RED: entry() never wrote guid
    assert isinstance(guid, str) and guid.startswith("Player-")
