"""Library specs for ADR 0447 D1/D4 (a late refusal names the skip; in-flight and answer
counts), authored by red-phase (ADR 0139) from the synthesized plan `0447_red_plan.md`.

Ratified interface pinned here (LibCaptureTooltip-1.0, LibStub MINOR 2 -> 3):
  * `lib.refuse(id, ownPending)`: an id failed as `not_loaded` flips to `not_found` and every
    key that ended under it is re-reported once as `onSkip(key, "not_found")` through the
    onSkip it ended through (no onFail, no request, no poll); otherwise unchanged;
  * `lib.fail(key, reason, onSkip, id)`: a 4th optional `id` remembers a not_loaded key;
  * `lib.inFlight(owner)` / `lib.answers(owner)`: the pacing counts of D4 (the answer window is
    the last NOT_LOADED_TICKS = 25 owner ticks).

Tags: [RED] fails today because the feature is missing; [GUARD] passes today and must stay.
"""
from __future__ import annotations

from tests.addons.capture.test_lib_capture_tooltip_0381 import (
    LIB_SRC,
    STABLE,
    attempt,
    boot,
    lib_minor_literal,
    lib_of,
    reader,
    run_src,
    skips,
    spy,
    with_minor,
)
from tests.addons.capture.test_lib_capture_tooltip_product_window_0376 import (
    evicted,
    host,
    host_body,
    until_true,
    wait_ticks,
)
from tests.wow_addon_harness import Addon

N = 25  # NOT_LOADED_TICKS
RETRIEVING = Addon.FOREVER_CLIENT_STRINGS["RETRIEVING_ITEM_INFO"]


def tick(lib, n=1, owner="walk"):
    for _ in range(n):
        lib.tick(owner)


def own_key_not_loaded(a, lib, id_, key=None, owner="walk"):
    """An uncached walk id requested and its own key attempted to not_loaded (the L-2 setup).
    Returns (spy, step)."""
    a.set_item_data_cached(id_, False)
    s = spy(a)
    lib.requestOnce(id_, owner)
    read = reader(a, s, STABLE)
    k = key or str(id_)

    def step():
        return attempt(a, lib, s, k, id_, read, owner=owner, timed=True)

    assert step() is False
    tick(lib, N, owner)
    assert step() is True
    return s, step


def host_not_loaded(a, lib, key, pid, owner="walk"):
    s, step = host(a, lib, key, pid, owner=owner)
    assert step() is False
    tick(lib, N, owner)
    assert step() is True
    return s, step


# ═════════════════════════ minor ═════════════════════════
def test_library_minor_is_three():
    """[RED] the library's MINOR is bumped from 2 to 3."""
    assert lib_minor_literal() == 3
    assert boot().lib_minor() == 3


# ═════════════════════════ late refusal ═════════════════════════
def test_late_refusal_corrects_the_walk_ids_own_key():
    """[RED] D1: an id's own key that ended not_loaded is re-reported not_found once."""
    a = boot()
    lib = lib_of(a)
    s, step = own_key_not_loaded(a, lib, 500)
    assert skips(s) == [("500", "not_loaded")]
    assert lib.failedReason(500) == "not_loaded"
    r1 = lib.refuse(500, False)
    r2 = lib.refuse(500, False)
    r3 = lib.refuse(500, True)
    assert (r1, r2, r3) == (True, False, False)
    assert skips(s) == [("500", "not_loaded"), ("500", "not_found")]
    assert lib.failedReason(500) == "not_found"
    assert s.fails == 0
    assert len(s.stored) == 0
    assert a.item_load_requests() == [500]


def test_late_refusal_corrects_regardless_of_own_pending():
    """[RED] D1: the correction is independent of ownPending (False and nil)."""
    outs = []
    for pending in (False, None):
        a = boot()
        lib = lib_of(a)
        s, _ = own_key_not_loaded(a, lib, 501)
        outs.append((lib.refuse(501, pending), skips(s)))
    assert outs == [(True, [("501", "not_loaded"), ("501", "not_found")])] * 2


def test_late_refusal_corrects_a_host_under_its_products_not_loaded():
    """[RED] D1: a host that ended under its product's not_loaded is corrected too."""
    a, lib = evicted(700, aged=40)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, N - 1)
    lib.tick("walk")
    assert step() is True
    assert skips(s) == [("800", "not_loaded")]
    r = lib.refuse(700, False)
    assert r is True
    assert lib.failedReason(700) == "not_found"
    assert skips(s) == [("800", "not_loaded"), ("800", "not_found")]
    assert s.fails == 0
    assert a.item_load_requests().count(700) == 2


def test_late_refusal_corrects_every_host_each_through_its_own_onskip():
    """[RED] D1: two hosts on one product (one ends by the expiry path, one by the failedSet
    memo path) are each corrected through their own onSkip."""
    a = boot()
    lib = lib_of(a)
    sA, stepA = host(a, lib, "800", 700)
    sB, stepB = host(a, lib, "801", 700)
    assert stepA() is False
    assert stepB() is False
    for _ in range(N - 1):
        lib.tick("walk")
        assert stepA() is False
        assert stepB() is False
    lib.tick("walk")
    assert stepA() is True
    assert stepB() is True
    assert skips(sA) == [("800", "not_loaded")]
    assert skips(sB) == [("801", "not_loaded")]
    assert lib.refuse(700, False) is True
    assert skips(sA) == [("800", "not_loaded"), ("800", "not_found")]
    assert skips(sB) == [("801", "not_loaded"), ("801", "not_found")]
    assert sA.fails == 0 and sB.fails == 0
    assert a.item_load_requests().count(700) == 1


def test_one_refusal_corrects_both_the_own_key_and_a_host():
    """[RED] D1: one refusal of id 700 corrects its own key and a host naming it."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(700, False)
    lib.requestOnce(700, "walk")
    sOwn = spy(a)
    readOwn = reader(a, sOwn, STABLE)
    sHost, stepH = host(a, lib, "800", 700)
    assert attempt(a, lib, sOwn, "700", 700, readOwn) is False
    assert stepH() is False
    tick(lib, N)
    assert attempt(a, lib, sOwn, "700", 700, readOwn) is True
    assert stepH() is True
    lib.refuse(700, False)
    assert skips(sOwn) == [("700", "not_loaded"), ("700", "not_found")]
    assert skips(sHost) == [("800", "not_loaded"), ("800", "not_found")]


def test_a_host_still_listed_as_awaiting_is_corrected_once():
    """[RED] D1: a single host still in the awaiting list is corrected exactly once."""
    a = boot()
    lib = lib_of(a)
    s, _ = host_not_loaded(a, lib, "800", 700)
    lib.refuse(700, False)
    assert len(skips(s)) == 2
    assert skips(s)[1] == ("800", "not_found")


def test_on_time_refusal_path_is_unchanged():
    """[GUARD] An awaiting host is ended not_found through onSkip and onFail (first-time path)."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(500, False)
    lib.requestOnce(500, "walk")
    s, step = host(a, lib, "800", 500)
    assert step() is False
    assert lib.refuse(500, True) is True
    assert lib.failedReason(500) == "not_found"
    assert skips(s) == [("800", "not_found")]
    assert s.fails == 1


def test_refusal_of_already_not_found_changes_nothing():
    """[GUARD] A refusal for an id already not_found returns false and reports nothing."""
    a = boot()
    lib = lib_of(a)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    assert lib.refuse(700, False) is True
    assert s.fails == 1
    assert lib.refuse(700, False) is False
    assert lib.refuse(700, True) is False
    assert skips(s) == [("800", "not_found")]
    assert s.fails == 1


def test_refusal_for_never_requested_id_changes_nothing():
    """[RED] (red only through the new count names) A never-requested id: false, no state, no
    request, nothing in flight and no answer."""
    a = boot()
    lib = lib_of(a)
    assert lib.refuse(9999, False) is False
    assert lib.failedReason(9999) is None
    assert a.item_load_requests() == []
    assert lib.inFlight("walk") == 0
    assert lib.answers("walk") == 0


def test_refuse_survives_garbage_ids():
    """[GUARD] Garbage ids return false without raising and record nothing."""
    a = boot()
    lib = lib_of(a)
    for x in (None, 0, -5, 0.5, "abc"):
        assert lib.refuse(x, False) is False
    assert lib.failedReason(0) is None
    assert lib.failedReason(-5) is None
    assert a.item_load_requests() == []


def test_a_key_that_ended_for_another_reason_is_not_reported():
    """[RED] D1: only keys that ended under not_loaded are corrected; a placeholder key and a
    refusal of its own (non-failed) id change nothing."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(810, True)
    sP = spy(a)
    readP = reader(a, sP, "return {lines={{leftText=%r}}}" % RETRIEVING)
    for _ in range(25):
        attempt(a, lib, sP, "810", 810, readP)
    assert skips(sP) == [("810", "placeholder")]
    sN, stepN = host(a, lib, "811", 701)
    assert stepN() is False
    tick(lib, N)
    assert stepN() is True
    assert skips(sN) == [("811", "not_loaded")]
    lib.refuse(701, False)
    lib.refuse(810, False)
    assert skips(sN) == [("811", "not_loaded"), ("811", "not_found")]
    assert skips(sP) == [("810", "placeholder")]
    assert lib.failedReason(810) is None


def test_late_refusal_corrects_a_link_owner_key():
    """[RED] D1 applies to every owner: a link-owner host is corrected."""
    a = boot()
    lib = lib_of(a)
    s, step = host(a, lib, "900", 702, owner="link")
    assert step() is False
    tick(lib, N, "link")
    assert step() is True
    lib.refuse(702, False)
    assert skips(s) == [("900", "not_loaded"), ("900", "not_found")]


def test_corrected_id_is_not_requested_or_reported_again():
    """[RED] D1: after the correction nothing is requested, polled or reported again."""
    a = boot()
    lib = lib_of(a)
    s, step = own_key_not_loaded(a, lib, 500)
    assert lib.refuse(500, False) is True
    assert lib.failedReason(500) == "not_found"
    reqs = list(a.item_load_requests())
    n = len(skips(s))
    a.set_item_data_cached(500, True)
    assert step() is True
    lib.tick("walk")
    assert step() is True
    rr = lib.requestOnce(500, "walk")
    assert len(skips(s)) == n
    assert a.item_load_requests() == reqs
    assert rr is False


def test_forget_then_refail_then_refuse_corrects_once():
    """[RED] D1/D2: the memory survives lib.forget; a key failed twice is corrected once."""
    a = boot()
    lib = lib_of(a)
    s, step = own_key_not_loaded(a, lib, 500)
    lib.forget("500")
    assert step() is True
    assert lib.refuse(500, False) is True
    assert lib.refuse(500, False) is False
    assert skips(s) == [("500", "not_loaded"), ("500", "not_loaded"), ("500", "not_found")]


def test_lib_fail_with_id_remembers_the_key():
    """[RED] item 3: `lib.fail(key, "not_loaded", onSkip, id)` remembers the key under id; without
    the id it is never corrected."""
    a = boot()
    lib = lib_of(a)
    own_key_not_loaded(a, lib, 520)  # sets failedSet[520] = not_loaded
    s2 = spy(a)
    lib.fail("k520", "not_loaded", s2.onSkip, 520)
    own_key_not_loaded(a, lib, 521)
    s3 = spy(a)
    lib.fail("k521", "not_loaded", s3.onSkip)
    assert lib.refuse(520, False) is True
    assert lib.refuse(521, False) is True
    assert skips(s2) == [("k520", "not_loaded"), ("k520", "not_found")]
    assert skips(s3) == [("k521", "not_loaded")]


def test_a_raising_onskip_does_not_strand_other_keys():
    """[RED] D1: each re-report is pcall-ed; a raising onSkip strands no other key."""
    a = boot()
    lib = lib_of(a)
    steps, spies = [], []
    for key in ("800", "801", "802"):
        s, step = host(a, lib, key, 700)
        if key == "800":
            a.lua.eval(
                "function(s) local o = s.onSkip; s.onSkip = function(k, r) o(k, r); "
                "if r == 'not_found' then error('boom') end end end")(s)
        spies.append(s)
        steps.append(step)
    for st in steps:
        assert st() is False
    for _ in range(N - 1):
        lib.tick("walk")
        for st in steps:
            assert st() is False
    lib.tick("walk")
    for st in steps:
        assert st() is True
    ok = lib.refuse(700, False)
    assert ok is True
    assert lib.failedReason(700) == "not_found"
    assert skips(spies[1])[-1] == ("801", "not_found")
    assert skips(spies[2])[-1] == ("802", "not_found")


def test_late_refusal_survives_a_higher_minor_upgrade():
    """[RED] D1/D2: the memory survives a higher-MINOR load over the live LibStub."""
    a = boot()
    lib = lib_of(a)
    s, _ = own_key_not_loaded(a, lib, 500)
    run_src(a.lua, with_minor(LIB_SRC.read_text(), 4))
    assert a.lib_minor() == 4
    assert lib_of(a).refuse(500, False) is True
    assert skips(s)[-1] == ("500", "not_found")


# ═════════════════════════ in flight / answers ═════════════════════════
def test_counts_start_at_zero():
    """[RED] D4: nothing requested, nothing counted, on either owner."""
    lib = lib_of(boot())
    assert [lib.inFlight("walk"), lib.inFlight("link"), lib.answers("walk"), lib.answers("link")] \
        == [0, 0, 0, 0]


def test_in_flight_counts_uncached_requests_per_owner():
    """[RED] D4: uncached requests count per owner; the cached one never does."""
    a = boot()
    lib = lib_of(a)
    for i, c in ((1, False), (2, False), (3, False), (4, True), (5, False)):
        a.set_item_data_cached(i, c)
    for i in (1, 2, 3, 4):
        lib.requestOnce(i, "walk")
    lib.requestOnce(5, "link")
    assert lib.inFlight("walk") == 3
    assert lib.inFlight("link") == 1
    assert lib.answers("walk") == 0 and lib.answers("link") == 0


def test_cached_at_request_is_neither_in_flight_nor_an_answer():
    """[RED] D4: a request for a cached item is neither, before and after it is stored."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(600, True)
    lib.requestOnce(600, "walk")
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)
    tick(lib, 3)
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)
    s = spy(a)
    read = reader(a, s, STABLE)
    assert until_true(lambda: attempt(a, lib, s, "600", 600, read)) is True
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)


def test_each_exit_moves_one_request_out_of_flight():
    """[RED] D4: a cache sighting and a refusal each take one request out of flight and count
    as one answer."""
    a = boot()
    lib = lib_of(a)
    for i in range(610, 614):
        a.set_item_data_cached(i, False)
        lib.requestOnce(i, "walk")
    lib.tick("walk")
    a.set_item_data_cached(610, True)
    s = spy(a)
    attempt(a, lib, s, "610", 610, reader(a, s, STABLE))
    assert (lib.inFlight("walk"), lib.answers("walk")) == (3, 1)
    lib.refuse(611, True)
    assert (lib.inFlight("walk"), lib.answers("walk")) == (2, 2)


def test_expiry_leaves_flight_by_age_and_is_not_an_answer():
    """[RED] D4: a request 25 ticks old is out of flight with no attempt evaluated, and an
    expiry is never an answer."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(612, False)
    lib.requestOnce(612, "walk")
    tick(lib, N - 1)
    assert lib.inFlight("walk") == 1
    lib.tick("walk")
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)
    s = spy(a)
    assert attempt(a, lib, s, "612", 612, reader(a, s, STABLE)) is True
    assert skips(s) == [("612", "not_loaded")]
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)


def test_answers_window_is_the_last_25_ticks():
    """[RED] D4: an answer recorded at clock 1 counts while clock - 1 < 25, i.e. through clock 25
    and not at clock 26."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(620, False)
    lib.requestOnce(620, "walk")
    lib.tick("walk")
    a.set_item_data_cached(620, True)
    s = spy(a)
    attempt(a, lib, s, "620", 620, reader(a, s, STABLE))
    assert lib.answers("walk") == 1
    tick(lib, 23)   # clock 24
    assert lib.answers("walk") == 1
    tick(lib, 1)    # clock 25
    assert lib.answers("walk") == 1
    tick(lib, 1)    # clock 26
    assert lib.answers("walk") == 0


def test_answers_and_flight_are_per_owner():
    """[RED] D4: each owner counts on its own clock."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(630, False)
    a.set_item_data_cached(631, False)
    lib.requestOnce(630, "link")
    lib.requestOnce(631, "walk")
    tick(lib, 30, "link")
    assert lib.inFlight("walk") == 1
    assert lib.refuse(631, True) is True
    assert (lib.inFlight("walk"), lib.answers("walk"), lib.answers("link")) == (0, 1, 0)
    a.set_item_data_cached(632, False)
    lib.requestOnce(632, "link")
    a.set_item_data_cached(632, True)
    s = spy(a)
    attempt(a, lib, s, "632", 632, reader(a, s, STABLE), owner="link")
    assert lib.answers("link") == 1
    assert lib.inFlight("link") == 0


def test_duplicate_request_and_a_shared_product_count_once():
    """[RED] D4: one request per id however many askers."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(640, False)
    lib.requestOnce(640, "walk")
    lib.requestOnce(640, "walk")
    steps = [host(a, lib, k, 641)[1] for k in ("820", "821")]
    for st in steps:
        st()
        st()
    assert lib.inFlight("walk") == 2
    reqs = a.item_load_requests()
    assert reqs.count(640) == 1 and reqs.count(641) == 1


def test_a_product_is_in_flight_and_its_caching_is_an_answer():
    """[RED] D4: a product the host requests is in flight; its caching is an answer."""
    a = boot()
    lib = lib_of(a)
    s, step = host(a, lib, "830", 650)
    step()
    assert (lib.inFlight("walk"), lib.answers("walk")) == (1, 0)
    a.set_item_data_cached(650, True)
    assert until_true(step) is True
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 1)
    assert len(s.stored) == 1


def test_an_evicted_products_fresh_request_re_enters_flight():
    """[RED] D4: the fresh request of an evicted product is in flight again."""
    a, lib = evicted(700, aged=5)
    s, step = host(a, lib, "800", 700)
    step()
    assert (lib.inFlight("walk"), lib.answers("walk")) == (1, 0)
    assert a.item_load_requests() == [700, 700]


def test_refusal_of_in_flight_id_nobody_awaits_is_an_answer():
    """[RED] D4: a refusal of an in-flight request is an answer even when refuse returns false."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(660, False)
    lib.requestOnce(660, "walk")
    assert lib.refuse(660, False) is False
    assert lib.failedReason(660) is None
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 1)
    assert lib.refuse(660, True) is True
    assert lib.failedReason(660) == "not_found"
    assert lib.answers("walk") == 1


def test_a_late_refusal_is_not_an_answer():
    """[RED] D4: a refusal of a request no longer in flight (expired) adds nothing."""
    a = boot()
    lib = lib_of(a)
    own_key_not_loaded(a, lib, 500)
    lib.refuse(500, False)
    assert (lib.inFlight("walk"), lib.answers("walk")) == (0, 0)


def test_an_orphaned_product_ages_out_of_flight():
    """[RED] D4: a product whose host ended (nobody reads it again) is out of flight by age
    alone, so it can never hold a slot."""
    a = boot()
    lib = lib_of(a)
    s, step = host(a, lib, "840", 701, 702)
    step()
    assert lib.inFlight("walk") == 2
    lib.refuse(702, False)
    assert lib.inFlight("walk") == 1
    assert lib.answers("walk") == 1
    tick(lib, N)
    assert lib.inFlight("walk") == 0


def test_refusal_at_age_25_before_expiry_is_evaluated_records_not_found():
    """[RED] (red through the count names) A refusal after 25 ticks with no attempt in between
    still records not_found, is no answer, and leaves no not_loaded report."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(670, False)
    lib.requestOnce(670, "walk")
    s = spy(a)
    read = reader(a, s, STABLE)
    assert attempt(a, lib, s, "670", 670, read) is False
    tick(lib, N)
    assert lib.refuse(670, True) is True
    assert lib.failedReason(670) == "not_found"
    assert lib.answers("walk") == 0
    assert lib.inFlight("walk") == 0
    attempt(a, lib, s, "670", 670, read)
    assert ("670", "not_loaded") not in skips(s)
