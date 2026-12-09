"""Host-side specs left from the Ironledger_Capture ``["mailReceived"]`` double-capture guard
(ADR 0247).

ADR 0399 amended 0247 D1: the per-slot fingerprint guard and its wholesale clear on
``MAIL_INBOX_UPDATE`` / ``MAIL_CLOSED`` are gone, replaced by a pending collection per slot
that the server's ack commits. The specs that pinned the wholesale clear and the
fingerprint were superseded and are replaced by the confirmation specs in
``tests/test_addon_mail_collection_confirm_0399.py``, which ADR 0404 in turn replaced (the bag-count rise
confirms, ``tests/addons/capture/test_mail_collection_confirm_0404.py``). Two survive here unchanged in meaning:

  * the ``MAIL_INBOX_UPDATE`` handler still runs the ADR 0065 inbox snapshot;
  * the version ratchet.
"""
from __future__ import annotations

from tests.wow_addon_harness import SCHEMA_VERSION, load_addon

COPPER = {"item_id": 2770, "name": "Copper Ore", "qty": 8}


def test_mail_inbox_update_still_captures_snapshot_alongside_guard_clear():
    """[GUARD] The ``MAIL_INBOX_UPDATE`` handling must NOT clobber the pre-existing ADR 0065
    inbox snapshot capture: captureMail() still runs and still writes ["mail"] when mailOpen
    is true. Regression pin."""
    a = load_addon()
    a.set_time(1000)
    a.mail_show()   # mailOpen=true; captureMail runs against empty inbox
    a.set_inbox([{"sender": "Alt", "subject": "s", "items": [COPPER]}])   # stage AFTER open
    a.fire("MAIL_INBOX_UPDATE")
    snap = a.char().get("mail")
    assert snap is not None and len(snap["list"]) == 1


def test_schema_version_ratchet_48():
    """[GUARD] ADR 0247 advanced SCHEMA_VERSION 47 -> 48. login() writes the DB (via the
    capture cascade), so the top-level ["v"] is observable and equals the addon's own
    SCHEMA_VERSION (parsed live from source by the harness, so this pin auto-follows later
    bumps rather than hard-coding a number)."""
    a = load_addon()
    a.login()
    assert a.db().get("v") == SCHEMA_VERSION
