"""Host-side specs for ADR 0376 D3/D7 product timing (issue #93), authored by red-phase
(ADR 0139) from the synthesized plan `0376_93_red_plan.md`.

The defect: a recipe's embedded product that was already requested once this session (walked as
its own id, or named by an earlier recipe) is never requested again, and its not_loaded window is
measured from that OLD request. A product the client has since evicted therefore fails the
recipe at once, long before the recipe has had NOT_LOADED_TICKS owner ticks to wait for the data.

Contract pinned here (the ratified interface adds no exported name):
  * a host that reads a product which is not cached while NO host is awaiting it issues a FRESH
    request, and NOT_LOADED_TICKS is counted on the reading owner's clock from that request;
  * a host that reads the product while another host awaits it joins that request (one request,
    one window); re-reads while waiting never re-request; a cached product requests nothing more;
  * a product still uncached NOT_LOADED_TICKS after the fresh request ends every host awaiting it
    under `onSkip(key, "not_loaded")` (no onFail); D3 is kept, so that reason is then remembered
    for the session (`failedReason`) and a later host fails at once with no new request;
  * `requestOnce` stays once-per-session and the walk's own-id timing is unchanged;
  * the library's LibStub MINOR is bumped.

Tags: [RED] fails today because the fresh request / fresh window is missing; [GUARD] passes
today and must stay green.
"""
from __future__ import annotations

from tests.addons.walk.test_recipe_tooltip_0376 import (
    PENDING,
    PRODUCT,
    RECIPE,
    WHOLE,
    WHOLE_STORED,
    flush,
    line,
    next_session,
    skipped,
    stage,
    stored_entry,
    walk,
)
from tests.addons.walk.test_lib_capture_tooltip_0381 import (
    attempt,
    boot,
    lib_minor_literal,
    lib_of,
    reader,
    skips,
    spy,
)

NOT_LOADED_TICKS = 25


# -- helpers ------------------------------------------------------------------------------------
def host_body(*pids, tooltip_type=0):
    nested = ",".join("{leftText='',tooltipType=%d,tooltipID=%d}" % (tooltip_type, p) for p in pids)
    return "return {lines={{leftText='Host'},%s}}" % nested


def evicted(pid=700, aged=40, owner="walk"):
    """A booted addon where `pid` was requested once (as a walk id), aged `aged` owner ticks,
    then evicted by the client (uncached again)."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(pid, True)
    lib.requestOnce(pid, owner)
    for _ in range(aged):
        lib.tick(owner)
    a.set_item_data_cached(pid, False)
    return a, lib


def host(a, lib, key, *pids, owner="walk", timed=True, item_id=None):
    """A cached host `key` reading a stable tooltip that names `pids`. Returns (spy, step) where
    step() is one attempt."""
    hid = item_id if item_id is not None else int(key)
    a.set_item_data_cached(hid, True)
    s = spy(a)
    read = reader(a, s, host_body(*pids))

    def step():
        return attempt(a, lib, s, key, hid, read, owner=owner, timed=timed)

    return s, step


def wait_ticks(lib, step, n, owner="walk"):
    """n x (tick, attempt); every attempt must still be waiting (False)."""
    for _ in range(n):
        lib.tick(owner)
        assert step() is False


def until_true(step, limit=3):
    for _ in range(limit):
        if step():
            return True
    return False


# -- unit: a fresh request when the recipe reads an evicted product -------------------------------
def test_evicted_product_gets_fresh_request_when_recipe_reads_it():
    """[RED] Product 700 was walked, then evicted; a recipe reading it issues a fresh request
    and is not failed instantly."""
    a, lib = evicted(700, aged=5)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    assert skips(s) == []
    assert len(s.stored) == 0
    assert a.item_load_requests() == [700, 700]
    assert lib.failedReason(700) is None


def test_evicted_product_recaches_within_window_host_stores_whole():
    """[RED] If the product re-caches inside the window the recipe stores exactly once, with no
    re-request per waiting tick."""
    a, lib = evicted(700, aged=5)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, 10)
    a.set_item_data_cached(700, True)
    assert until_true(step) is True
    assert len(s.stored) == 1
    assert skips(s) == []
    assert s.fails == 0
    assert a.item_load_requests().count(700) == 2
    assert step() is True
    assert len(s.stored) == 1


def test_evicted_product_never_recaches_fails_only_on_25th_tick_from_new_request():
    """[RED] The window is counted from the fresh request, not the old one (40 ticks old)."""
    a, lib = evicted(700, aged=40)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1)
    assert skips(s) == []
    lib.tick("walk")
    assert step() is True
    assert skips(s) == [("800", "not_loaded")]
    assert len(s.stored) == 0
    assert s.fails == 0
    assert a.item_load_requests().count(700) == 2


def test_product_caching_on_the_25th_tick_stores_not_not_loaded():
    """[RED] A product that caches on the 25th tick after the fresh request still stores the
    recipe, never a not_loaded skip."""
    a, lib = evicted(700, aged=40)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1)
    lib.tick("walk")
    a.set_item_data_cached(700, True)
    assert until_true(step) is True
    assert ("800", "not_loaded") not in skips(s)
    assert len(s.stored) == 1


def test_product_not_loaded_on_its_fresh_window_fails_later_hosts_at_once():
    """[RED] D3 kept: once a product ended not_loaded on its fresh window, a later host naming
    it fails at once with that reason and no new request."""
    a, lib = evicted(700, aged=40)
    s1, step1 = host(a, lib, "800", 700)
    assert step1() is False
    wait_ticks(lib, step1, NOT_LOADED_TICKS - 1)
    lib.tick("walk")
    assert step1() is True
    assert skips(s1) == [("800", "not_loaded")]
    assert a.item_load_requests().count(700) == 2
    s2, step2 = host(a, lib, "801", 700)
    assert step2() is True
    assert skips(s2) == [("801", "not_loaded")]
    assert a.item_load_requests().count(700) == 2
    assert lib.failedReason(700) == "not_loaded"


def test_product_evicted_again_after_a_stored_host_gets_a_fresh_request_for_the_next_host():
    """[RED] Sequential success: host 800 waits on evicted 700, 700 re-caches, 800 stores; 700 is
    evicted AGAIN and host 801 reading it issues a third request, waits, then stores."""
    a, lib = evicted(700, aged=40)
    s1, step1 = host(a, lib, "800", 700)
    assert step1() is False
    wait_ticks(lib, step1, 3)
    a.set_item_data_cached(700, True)
    assert until_true(step1) is True
    assert len(s1.stored) == 1 and skips(s1) == []
    assert a.item_load_requests().count(700) == 2
    a.set_item_data_cached(700, False)
    s2, step2 = host(a, lib, "801", 700)
    assert step2() is False
    assert skips(s2) == []
    assert a.item_load_requests().count(700) == 3
    wait_ticks(lib, step2, 3)
    a.set_item_data_cached(700, True)
    assert until_true(step2) is True
    assert len(s2.stored) == 1 and skips(s2) == []
    assert a.item_load_requests().count(700) == 3


# -- unit: refusals (not_found) -------------------------------------------------------------------
def test_refused_product_stays_failed_later_host_immediately_no_request():
    """[GUARD] A product the client refused is not polled again: a later host fails at once
    with not_found and no new request."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(904, False)
    s1, step1 = host(a, lib, "903", 904)
    assert step1() is False
    assert lib.refuse(904) is True
    assert skips(s1) == [("903", "not_found")] and s1.fails == 1
    s2, step2 = host(a, lib, "910", 904)
    assert step2() is True
    assert skips(s2) == [("910", "not_found")]
    assert a.item_load_requests().count(904) == 1
    assert lib.failedReason(904) == "not_found"
    assert lib.refuse(904) is False


def test_product_refused_as_its_own_walk_id_fails_later_recipe_not_found_with_no_request():
    """[GUARD] A product refused as its own walk id fails a later recipe naming it, no request."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(700, False)
    lib.requestOnce(700, "walk")
    assert lib.refuse(700, True) is True
    s, step = host(a, lib, "800", 700)
    assert step() is True
    assert skips(s) == [("800", "not_found")]
    assert a.item_load_requests() == [700]


def test_refusal_during_a_fresh_request_window_ends_the_waiting_host_not_found():
    """[RED] A refusal that arrives on the fresh request ends the host waiting on it under
    not_found, once, through onFail."""
    a, lib = evicted(700, aged=40)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, 5)
    assert a.item_load_requests().count(700) == 2
    assert lib.refuse(700) is True
    assert skips(s) == [("800", "not_found")]
    assert s.fails == 1
    for _ in range(40):
        lib.tick("walk")
        assert step() is True
    assert skips(s) == [("800", "not_found")]
    assert a.item_load_requests().count(700) == 2
    assert lib.failedReason(700) == "not_found"


# -- unit: whose clock, first reads, joins ---------------------------------------------------------
def test_link_owner_fresh_request_is_timed_on_link_clock_only():
    """[RED] A link host's fresh request is timed on the link clock; walk ticks never age it."""
    a, lib = evicted(700, aged=30, owner="walk")
    s, step = host(a, lib, "item:905", 700, owner="link", timed=False, item_id=905)
    assert step() is False
    assert a.item_load_requests().count(700) == 2
    wait_ticks(lib, step, 100, owner="walk")
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1, owner="link")
    assert skips(s) == []
    lib.tick("link")
    assert step() is True
    assert skips(s) == [("item:905", "not_loaded")]


def test_first_read_before_any_tick_expires_on_25th_tick():
    """[GUARD] A product never requested before, first read before any tick of the owner."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(710, False)
    s, step = host(a, lib, "item:711", 710, owner="link", timed=False, item_id=711)
    assert step() is False
    assert a.item_load_requests() == [710]
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1, owner="link")
    lib.tick("link")
    assert step() is True
    assert skips(s) == [("item:711", "not_loaded")]


def test_product_never_requested_before_still_requested_once_and_timed():
    """[GUARD] The ordinary path: first request, 25 ticks, not_loaded."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(720, False)
    s, step = host(a, lib, "820", 720)
    assert step() is False
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1)
    lib.tick("walk")
    assert step() is True
    assert a.item_load_requests() == [720]
    assert skips(s) == [("820", "not_loaded")]


def test_waiting_attempts_do_not_re_request_every_tick():
    """[RED] 20 waiting ticks make exactly one fresh request (old + fresh == 2)."""
    a, lib = evicted(700, aged=5)
    s, step = host(a, lib, "800", 700)
    assert step() is False
    wait_ticks(lib, step, 20)
    assert a.item_load_requests().count(700) == 2


def test_two_hosts_waiting_concurrently_share_one_request():
    """[GUARD] Two hosts reading the same uncached product in one tick share one request, and a
    refusal ends both once each."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(904, False)
    s1, step1 = host(a, lib, "903", 904)
    s2, step2 = host(a, lib, "906", 904)
    assert step1() is False
    assert step2() is False
    assert a.item_load_requests().count(904) == 1
    assert lib.refuse(904) is True
    assert skips(s1) == [("903", "not_found")]
    assert skips(s2) == [("906", "not_found")]


def test_concurrent_hosts_on_evicted_product_share_one_fresh_request():
    """[RED] A walk host and a link host reading the evicted product share the one fresh request
    (old + one fresh == 2, never 3); both store after it re-caches."""
    a, lib = evicted(700, aged=30)
    sw, stepw = host(a, lib, "941", 700, owner="walk", timed=True)
    sl, stepl = host(a, lib, "item:941x", 700, owner="link", timed=False, item_id=942)
    assert stepw() is False
    assert stepl() is False
    for _ in range(3):
        lib.tick("walk")
        lib.tick("link")
    assert stepw() is False
    assert stepl() is False
    assert a.item_load_requests().count(700) == 2
    a.set_item_data_cached(700, True)
    assert until_true(stepw) is True
    assert until_true(stepl) is True
    assert len(sw.stored) == 1 and len(sl.stored) == 1
    assert skips(sw) == [] and skips(sl) == []
    assert a.item_load_requests().count(700) == 2


def test_hosts_waiting_in_one_window_all_end_not_loaded_without_a_third_request():
    """[RED] Two walk hosts waiting on one fresh request both end not_loaded when it expires,
    with no third request; D3 remembers the reason."""
    a, lib = evicted(700, aged=30)
    s1, step1 = host(a, lib, "943", 700)
    s2, step2 = host(a, lib, "944", 700)
    assert step1() is False
    assert step2() is False
    for _ in range(NOT_LOADED_TICKS):
        lib.tick("walk")
    assert step1() is True
    assert step2() is True
    assert skips(s1) == [("943", "not_loaded")]
    assert skips(s2) == [("944", "not_loaded")]
    assert a.item_load_requests() == [700, 700]
    assert lib.failedReason(700) == "not_loaded"


def test_only_the_evicted_product_is_rerequested_among_several():
    """[RED] A host naming a cached product and an evicted one re-requests only the evicted one."""
    a = boot()
    lib = lib_of(a)
    for pid in (700, 701):
        a.set_item_data_cached(pid, True)
        lib.requestOnce(pid, "walk")
    for _ in range(40):
        lib.tick("walk")
    a.set_item_data_cached(701, False)
    s, step = host(a, lib, "800", 700, 701)
    assert step() is False
    wait_ticks(lib, step, NOT_LOADED_TICKS - 1)
    assert skips(s) == []
    lib.tick("walk")
    assert step() is True
    assert a.item_load_requests().count(700) == 1
    assert a.item_load_requests().count(701) == 2
    assert skips(s) == [("800", "not_loaded")]


def test_same_product_named_twice_in_one_host_is_one_fresh_request():
    """[RED] A host that names an evicted product twice makes one fresh request."""
    a, lib = evicted(700, aged=5)
    s, step = host(a, lib, "800", 700, 700)
    assert step() is False
    assert a.item_load_requests().count(700) == 2


def test_non_item_tooltip_type_line_requests_nothing():
    """[GUARD] A non-item tooltipType line is not a product: nothing is requested, host stores."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(700, False)
    a.set_item_data_cached(800, True)
    s = spy(a)
    read = reader(a, s, host_body(700, tooltip_type=2))
    assert until_true(lambda: attempt(a, lib, s, "800", 800, read), limit=4) is True
    assert 700 not in list(a.item_load_requests())
    assert len(s.stored) == 1
    assert skips(s) == []


def test_own_id_not_loaded_is_unchanged_and_still_remembered():
    """[GUARD] A walk id that never answers ends not_loaded on the 25th tick, is remembered, and
    is neither re-requested nor re-reported."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(13, False)
    s = spy(a)
    read = reader(a, s, "return {lines={{leftText='Stable'}}}")
    lib.requestOnce(13, "walk")
    for _ in range(NOT_LOADED_TICKS):
        lib.tick("walk")
    assert attempt(a, lib, s, "13", 13, read) is True
    assert skips(s) == [("13", "not_loaded")]
    assert lib.failedReason(13) == "not_loaded"
    assert attempt(a, lib, s, "13", 13, read) is True
    assert skips(s) == [("13", "not_loaded")]
    assert a.item_load_requests() == [13]


def test_product_whose_own_walk_id_ended_not_loaded_fails_later_recipe_with_no_request():
    """[GUARD] A product whose OWN walk id ended not_loaded is failed for later recipes, at
    once, with no request."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(700, False)
    s0 = spy(a)
    read0 = reader(a, s0, "return {lines={{leftText='Stable'}}}")
    lib.requestOnce(700, "walk")
    for _ in range(NOT_LOADED_TICKS):
        lib.tick("walk")
    assert attempt(a, lib, s0, "700", 700, read0) is True
    assert lib.failedReason(700) == "not_loaded"
    s, step = host(a, lib, "800", 700)
    assert step() is True
    assert skips(s) == [("800", "not_loaded")]
    assert a.item_load_requests() == [700]


def test_finished_host_never_requests_again():
    """[GUARD] Once a host has finished under not_loaded, more ticks and attempts add no skip
    and no request."""
    a, lib = evicted(700, aged=40)
    s, step = host(a, lib, "800", 700)
    for _ in range(NOT_LOADED_TICKS + 1):
        if step():
            break
        lib.tick("walk")
    assert skips(s) == [("800", "not_loaded")]
    requests = list(a.item_load_requests())
    for _ in range(5):
        lib.tick("walk")
        assert step() is True
    assert len(skips(s)) == 1
    assert list(a.item_load_requests()) == requests


def test_product_evicted_mid_host_read_is_requested_again_not_failed():
    """[RED] A product that is cached at the host's first read and evicted while the host is
    still unstable is requested again, not failed on the stale request."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(950, True)
    a.set_item_data_cached(951, True)
    s = spy(a)
    read = reader(a, s, "return {lines={{leftText='n'..s.reads},"
                        "{leftText='',tooltipType=0,tooltipID=950}}}")
    assert attempt(a, lib, s, "951", 951, read) is False
    assert a.item_load_requests() == [950]
    a.set_item_data_cached(950, False)
    for _ in range(40):
        lib.tick("walk")
    assert attempt(a, lib, s, "951", 951, read) is False
    assert skips(s) == []
    assert a.item_load_requests() == [950, 950]
    for _ in range(NOT_LOADED_TICKS):
        lib.tick("walk")
    assert attempt(a, lib, s, "951", 951, read) is True
    assert skips(s) == [("951", "not_loaded")]


def test_cached_product_never_causes_second_request_across_many_hosts():
    """[GUARD] A cached product is 'ok' for every host: one request in all."""
    a = boot()
    lib = lib_of(a)
    a.set_item_data_cached(960, True)
    for i in range(961, 966):
        s, step = host(a, lib, str(i), 960)
        step()
        assert step() is True
        assert len(s.stored) == 1
        assert skips(s) == []
    assert a.item_load_requests().count(960) == 1


def test_library_minor_is_bumped():
    """[RED] The library changed, so its LibStub MINOR moves past 1."""
    assert lib_minor_literal() >= 2


# -- integration: the real Ironledger_Walk ticker --------------------------------------------------------
def _recipe_waiting_on_evicted_product():
    """PRODUCT walked and stored, then evicted; RECIPE (walked after it) becomes readable and
    names it. Flushes until the recipe's product request is the third request in the log."""
    a = walk([PRODUCT, RECIPE])
    stage(a, PRODUCT, [line("Scarlet Soldier's Helmet"), line("Binds when equipped")], cached=True)
    a.set_item_data_cached(RECIPE, False)
    a.login()
    flush(a, 4)
    stored_entry(a, PRODUCT)
    a.set_item_data_cached(PRODUCT, False)
    stage(a, RECIPE, PENDING, cached=True)
    for _ in range(6):
        flush(a)
        if a.item_load_requests().count(PRODUCT) >= 2:
            break
    return a


def test_walk_evicted_product_before_recipe_read_recipe_stores_after_recache():
    """[RED] The recipe is not failed instantly: it waits on a fresh product request and stores
    whole once the product re-caches."""
    a = _recipe_waiting_on_evicted_product()
    assert a.item_load_requests() == [PRODUCT, RECIPE, PRODUCT]
    flush(a, 5)
    assert skipped(a) == {}
    assert a.item_load_requests().count(PRODUCT) == 2
    a.set_item_data_cached(PRODUCT, True)
    a.set_tooltip_data(RECIPE, WHOLE)
    flush(a, 3)
    assert stored_entry(a, RECIPE)["lines"] == WHOLE_STORED
    assert skipped(a) == {}
    assert a.item_load_requests().count(PRODUCT) == 2


def test_walk_never_recached_product_ends_recipe_not_loaded_exactly_25_ticks_after_fresh_request():
    """[RED] Counted from the fresh request: nothing for 24 more ticks after the request tick
    plus 24, not_loaded on the 25th."""
    a = _recipe_waiting_on_evicted_product()
    assert a.item_load_requests() == [PRODUCT, RECIPE, PRODUCT]
    flush(a, NOT_LOADED_TICKS - 1)
    assert skipped(a) == {}
    flush(a)
    assert skipped(a) == {RECIPE: "not_loaded"}
    flush(a, 20)
    assert skipped(a) == {RECIPE: "not_loaded"}
    assert a.item_load_requests() == [PRODUCT, RECIPE, PRODUCT]
    assert a.error_handler_calls() == []


def test_walk_refusal_event_on_fresh_request_records_not_found_for_recipe():
    """[RED] A refusal for the product's fresh request records not_found against the recipe."""
    a = _recipe_waiting_on_evicted_product()
    assert a.item_load_requests() == [PRODUCT, RECIPE, PRODUCT]
    a.item_data_load_result(PRODUCT, False)
    assert skipped(a) == {RECIPE: "not_found"}
    flush(a, 40)
    assert skipped(a) == {RECIPE: "not_found"}
    assert a.item_load_requests().count(PRODUCT) == 2
    assert a.error_handler_calls() == []


def test_walk_product_window_does_not_age_in_combat():
    """[RED] Combat ticks do not advance the fresh product window."""
    a = _recipe_waiting_on_evicted_product()
    assert a.item_load_requests() == [PRODUCT, RECIPE, PRODUCT]
    a.set_in_combat(True)
    flush(a, 40)
    a.set_in_combat(False)
    assert skipped(a) == {}
    flush(a, NOT_LOADED_TICKS - 1)
    assert skipped(a) == {}
    flush(a)
    assert skipped(a) == {RECIPE: "not_loaded"}


def test_walk_not_loaded_recipe_is_retried_next_session_and_stores():
    """[GUARD] A recipe that ended not_loaded is retried next session and stores whole."""
    a = _recipe_waiting_on_evicted_product()
    flush(a, 60)
    assert skipped(a) == {RECIPE: "not_loaded"}
    b = next_session(a, [PRODUCT, RECIPE])
    stage(b, PRODUCT, [line("Scarlet Soldier's Helmet"), line("Binds when equipped")], cached=True)
    stage(b, RECIPE, WHOLE, cached=True)
    b.login()
    flush(b, 6)
    assert stored_entry(b, RECIPE)["lines"] == WHOLE_STORED
    assert skipped(b) == {}
    assert b.item_load_requests().count(PRODUCT) == 1
