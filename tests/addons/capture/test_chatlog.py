"""Host-side specs for Ironledger_Capture enabling WoW's native chat logging on login (ADRs 0193/0110).

RED PHASE (test-designer, ADR 0089): the feature does not exist yet. ADR 0193 adds ONE guarded
line to the addon's ``PLAYER_LOGIN`` handler — ``if LoggingChat then LoggingChat(true) end`` —
mirroring the sibling ``if GuildRoster then GuildRoster() end`` in the same block. ``LoggingChat``
is the real WoW API behind the ``/chatlog`` slash command: called with ``true`` it turns native
chat logging ON so ``WoWChatLog.txt`` is written live (the out-of-client whisper notifier tails
it); called with NO argument it returns the current state. ``/chatlog`` resets each session, so
re-enabling on every login guarantees the log is always fresh with no operator action.

This facet is UNLIKE every other Ironledger_Capture facet: it emits an API CALL, not a
``Ironledger_CaptureDB`` write, so there is nothing in ``a.db()`` to assert on. These specs boot the
**real, unmodified** addon through the mock WoW client (``wow_addon_harness``) and read the toggle
back through two harness accessors added for ADR 0193:
  * ``a.chat_logging_enabled()`` → ``LoggingChat()`` (no-arg read): ``None`` until enabled, ``True``
    once the login handler flips it;
  * ``a.chat_logging_calls()`` → the mock's count of enabling ``LoggingChat(<arg>)`` calls.

The harness mock ``LoggingChat`` was added alongside the other prelude globals (near
``RequestTimePlayed``); it records the last set-value and a call count so the login side-effect is
asserted directly. It is purely additive — the pre-0193 addon never calls it.

Every login-driven assertion here reds for the right reason: today the ``PLAYER_LOGIN`` handler
seeds every capture facet (so the char record IS created — the ``name == "Bob"`` sanity anchor
passes) but NEVER calls ``LoggingChat``, so ``chat_logging_calls()`` stays 0 and
``chat_logging_enabled()`` stays ``None``.
"""
from __future__ import annotations

from tests.wow_addon_harness import load_addon


def test_login_enables_native_chat_logging():
    """The core behavior: a normal login snapshot (PLAYER_LOGIN) enables native chat logging.
    Before login the toggle is untouched (calls 0, state None) — proving the enable is caused by
    LOGIN, not merely by loading the addon. After login the char record is populated (name == "Bob"
    sanity anchor proving the handler ran end-to-end) AND chat logging is on. Reds now: the handler
    seeds the char record but never calls LoggingChat, so the state stays None and the count 0."""
    a = load_addon()

    # before login: untouched (this contrast passes now and must stay true — the enable is a
    # login side-effect, not an addon-load side-effect)
    assert a.chat_logging_calls() == 0
    assert not a.chat_logging_enabled()          # None (nil) → falsy

    a.login()

    assert a.char().get("name") == "Bob"         # login handler ran end-to-end (sanity anchor)
    assert a.chat_logging_enabled() is True       # RED: LoggingChat(true) not called yet
    assert a.chat_logging_calls() >= 1            # RED: no enabling call recorded


def test_login_enables_with_true_specifically():
    """The login handler calls LoggingChat with ``true`` specifically (turning logging ON), not
    some other / falsy value: the recorded SET-VALUE read back via the no-arg LoggingChat() is
    exactly boolean True. Reds now: LoggingChat is never called, so the read-back is None."""
    a = load_addon()
    a.login()
    assert a.char().get("name") == "Bob"          # sanity anchor: login ran
    assert a.chat_logging_enabled() is True        # RED: not enabled with True (still None)


def test_second_login_re_enables_idempotently():
    """Idempotent / re-fires: /chatlog resets each session, so EACH login must re-enable. Two
    PLAYER_LOGIN fires on the same instance enable it once apiece — the call count equals the number
    of logins (the ADR pins exactly one guarded call per login) and the state stays True. Reds now:
    neither login calls LoggingChat, so the count is 0."""
    a = load_addon()
    a.login()
    a.login()
    assert a.char().get("name") == "Bob"          # sanity anchor: logins ran
    assert a.chat_logging_calls() == 2             # RED: one enabling call per login (0 today)
    assert a.chat_logging_enabled() is True        # RED: still on after the re-enable


def test_reload_re_enables_on_fresh_boot():
    """A ``/reload`` is a fresh addon boot with a fresh session (native chat logging OFF again), so
    each freshly-booted+logged-in instance re-enables it independently: every ``load_addon()`` +
    ``login()`` yields state True with exactly one enabling call. Reds now: a fresh login never
    enables logging, so each instance stays at 0 / None."""
    for _ in range(2):
        a = load_addon()
        a.login()
        assert a.char().get("name") == "Bob"      # sanity anchor: login ran
        assert a.chat_logging_enabled() is True    # RED: not enabled on this fresh boot
        assert a.chat_logging_calls() == 1         # RED: exactly one enabling call per fresh login
