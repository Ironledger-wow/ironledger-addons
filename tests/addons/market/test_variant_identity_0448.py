"""ADR 0448 Batch B: the decoder (D1, D2). Red phase (ADR 0139).

`ironledger.store.item_link.parse_key` decodes an item key by reversing Ironledger_Market's compression
(each character of code `57 + n`, n >= 2, is n colons) and reading item id, enchant,
four gems, suffix, bonus count and ids, modifier count and `(type, value)` pairs.
`parse_link` gains `bonus_ids`. `variant_of` reads one identity
`(item_id, enchant, suffix, sorted bonus ids)` from a key, a link or a bare item string;
`variant_token` / `parse_variant_token` carry it as text (rulings R2 to R6 of the plan).

Every import of a new name is lazy (inside the shim), so each test fails on its own
with its own ImportError instead of one collection error hiding the rest.
"""
from __future__ import annotations

import dataclasses
import re

import pytest

from tests.variant_helpers import forever_key, forever_link, v4key

# Real links from the live data (tests/ironledger/store/test_item_link.py's fixtures).
L_TUNIC = '|cff1eff00|Hitem:2817:15:::::::14::::::::::|h[Soft Leather Tunic]|h|r'
L_LEGGING = '|cff1eff00|Hitem:15117::::::1191:1025529472:26::::::::::|h[Rigid Leggings of the Bear]|h|r'
L_SHIRT = "|cffffffff|Hitem:148::::::::14::::::::::|h[Rugged Trapper's Shirt]|h|r"
L_BONUS = ('|cff1eff00|Hitem:4566::::::::16:1490:::1:12918|h'
           '[Sturdy Quarterstaff of Magic]|h|r')


# ── lazy shims ────────────────────────────────────────────────────────────────────
def parse_key(key):
    from ironledger.store.item_link import parse_key as fn
    return fn(key)


def parse_link(link):
    from ironledger.store.item_link import parse_link as fn
    return fn(link)


def ParsedKey(*args):
    from ironledger.store.item_link import ParsedKey as cls
    return cls(*args)


def Variant(*args):
    from ironledger.store.item_link import Variant as cls
    return cls(*args)


def variant_of(s):
    from ironledger.store.item_link import variant_of as fn
    return fn(s)


def variant_token(v):
    from ironledger.store.item_link import variant_token as fn
    return fn(v)


def parse_variant_token(s):
    from ironledger.store.item_link import parse_variant_token as fn
    return fn(s)


# ── the helpers themselves (guard: they already hold) ─────────────────────────────
def test_helpers_reproduce_the_context_table_literals():
    """[GUARD] The builders agree with the five Context-table keys and with the
    compression of the link they build."""
    assert forever_key(727, bonus=(12728,)) == 'i727@1:12728'
    assert forever_key(10300, mods=((28, 5247),)) == 'i10300A1:28:5247'
    assert forever_key(10421, enchant=254) == 'i10421:254'
    assert forever_key(14090, enchant=15, bonus=(12729,)) == 'i14090:15?1:12729'
    assert forever_key(10001) == 'i10001'
    assert forever_key(10057, enchant=1892, suffix=1860) == 'i10057:1892>1860'
    assert forever_key(4564, suffix=672) == 'i4564?672'
    assert forever_link(727, bonus=(12728,), name='X', level=60) == (
        '|cff1eff00|Hitem:727::::::::60::::1:12728|h[X]|h|r')
    for kw in (dict(), dict(bonus=(12728,)), dict(enchant=254),
               dict(enchant=15, bonus=(12729,)), dict(suffix=1860, enchant=1892),
               dict(mods=((28, 5247),))):
        assert v4key(forever_link(7, **kw)) == forever_key(7, **kw), kw


# ── D1: parse_key ─────────────────────────────────────────────────────────────────
def test_parse_key_decodes_every_context_shape():
    """One rule decodes all five Forever shapes and both Era shapes."""
    cases = [
        ('i727@1:12728', (727, None, None, (12728,), ())),
        ('i10300A1:28:5247', (10300, None, None, (), ((28, 5247),))),
        ('i10421:254', (10421, 254, None, (), ())),
        ('i14090:15?1:12729', (14090, 15, None, (12729,), ())),
        ('i14090:15?1:12729:1:28:5247', (14090, 15, None, (12729,), ((28, 5247),))),
        ('i10001', (10001, None, None, (), ())),
        ('i4564?672', (4564, None, 672, (), ())),
        ('i10057:1892>1860', (10057, 1892, 1860, (), ())),
        ('i6543', (6543, None, None, (), ())),
        ('i6543?1009', (6543, None, 1009, (), ())),
    ]
    for key, fields in cases:
        assert parse_key(key) == ParsedKey(*fields), key
    # a key built field by field decodes all three of enchant, bonus and modifier
    built = forever_key(14090, enchant=15, bonus=(12729,), mods=((28, 5247),))
    assert parse_key(built) == ParsedKey(14090, 15, None, (12729,), ((28, 5247),))


def test_parse_key_colon_form_is_the_enchant_field():
    """D1 corrects 0308 D7: `i<id>:<n>` is the enchant, never a suffix."""
    assert parse_key('i792:852') == ParsedKey(792, 852, None, (), ())
    assert parse_key('i15117:1191') == ParsedKey(15117, 1191, None, (), ())


def test_parse_key_multiple_bonus_ids_keep_written_order():
    assert parse_key('i1@2:11:12').bonus_ids == (11, 12)
    assert parse_key('i1@2:12:11').bonus_ids == (12, 11)
    zero = parse_key('i1@0')
    assert zero.bonus_ids == () and zero.modifiers == ()


def test_parse_key_gems_are_read_past_not_returned():
    """A gem sits between enchant and suffix: it shifts nothing and is not identity."""
    gem = forever_key(500, gems=(0, 0, 0, 7))
    assert gem == 'i500>7'
    assert parse_key(gem) == ParsedKey(500, None, None, (), ())
    shifted = forever_key(500, gems=(3,), suffix=672)
    assert parse_key(shifted) == ParsedKey(500, None, 672, (), ())
    assert variant_of(gem) == variant_of('i500')


def test_parse_key_zero_fields_are_absent():
    assert parse_key('i6543?0') == ParsedKey(6543, None, None, (), ())
    assert parse_key('i6543:0') == ParsedKey(6543, None, None, (), ())


@pytest.mark.parametrize('bad', [
    None, '', 'i', 'iabc', ' i12', 'I12', '12', 'i-5', 'i1.5', 'i12 ', 'item:12',
    'i12@x:5', '6543?1009', L_TUNIC, L_BONUS,
])
def test_parse_key_non_keys_are_none(bad):
    assert parse_key(bad) is None


@pytest.mark.parametrize('truncated', ['i12@3:11', 'i12@2:11', 'i12@1', 'i12@1:abc'])
def test_parse_key_truncated_or_non_numeric_bonus_section_is_none(truncated):
    """R3: a partial bonus list would merge distinct markets, so it has no identity."""
    assert parse_key(truncated) is None
    assert variant_of(truncated) is None


def test_parse_key_malformed_modifier_tail_keeps_identity():
    """R3: modifiers are not identity, so a bad modifier tail cannot change the variant."""
    short = parse_key('i10300A2:28:5247')
    assert short is not None and short.item_id == 10300
    assert short.modifiers == ((28, 5247),)
    pair_missing = parse_key('i10300A1:28')
    assert pair_missing is not None and pair_missing.modifiers == ()
    base = variant_of('i10300')
    assert variant_of('i10300A2:28:5247') == base
    assert variant_of('i10300A1:28') == base


def test_parse_key_never_raises_on_extreme_input():
    for hostile in ('i99999999999999999999@1:2', 'i1~', 'i1~1', chr(0), 'i1\x7f',
                    'i' + '9' * 10000, 'i1@' + '1' * 5000):
        result = parse_key(hostile)
        assert result is None or result.item_id >= 0


# ── D2: parse_link gains bonus ids ────────────────────────────────────────────────
def test_parse_link_reads_bonus_ids():
    link = "|cff1eff00|Hitem:10264::::::::60::::1:12728|h[Adventurer's Tunic of Agility]|h|r"
    parsed = parse_link(link)
    assert parsed.bonus_ids == (12728,)
    assert (parsed.item_id, parsed.enchant_id, parsed.property_id, parsed.name) == (
        10264, None, None, "Adventurer's Tunic of Agility")
    assert parse_link(L_BONUS).bonus_ids == (12918,)
    two = '|Hitem:14090:15:::::::60::::2:12729:12730:1:28:5247|h[X]|h'
    parsed = parse_link(two)
    assert (parsed.item_id, parsed.enchant_id, parsed.bonus_ids) == (14090, 15, (12729, 12730))
    # a modifier pair after the ids is never read as a bonus id
    assert parse_link(forever_link(727, bonus=(12911,), mods=((28, 5247),))).bonus_ids == (12911,)
    assert parse_link(forever_link(727, bonus=(12911, 99))).bonus_ids == (12911, 99)


def test_parse_link_bonus_ids_absent_or_zero():
    for link in (L_TUNIC, L_LEGGING, L_SHIRT, 'Hitem:12345',
                 '|Hitem:4566::::::::16:1490:::0:|h[x]|h',
                 forever_link(727, mods=((28, 5247),))):
        assert parse_link(link).bonus_ids == (), link


def test_parse_link_malformed_bonus_section_still_returns_the_item():
    for link in ('Hitem:4566::::::::16:1490:::1:abc|h',
                 'Hitem:4566::::::::16:1490:::2:12918|h',
                 'Hitem:4566::::::::16:1490:::x:1|h'):
        assert parse_link(link).item_id == 4566, link


def test_variant_of_link_with_malformed_bonus_section_is_none():
    assert variant_of('Hitem:4566::::::::16:1490:::1:abc|h') is None
    assert variant_of('Hitem:4566::::::::16:1490:::2:12918|h') is None


# ── D2: one identity from a key, a link or an item string ─────────────────────────
def _cls(name):
    import ironledger.store.item_link as m
    return getattr(m, name)


def test_identity_types_field_order():
    assert [f.name for f in dataclasses.fields(_cls('ParsedKey'))] == [
        'item_id', 'enchant_id', 'suffix_id', 'bonus_ids', 'modifiers']
    assert [f.name for f in dataclasses.fields(_cls('Variant'))] == [
        'item_id', 'enchant_id', 'suffix_id', 'bonus_ids']
    assert dataclasses.fields(_cls('ParsedLink'))[-1].name == 'bonus_ids'


def test_key_and_link_of_the_same_variant_agree_on_identity_and_token():
    cases = [
        dict(),
        dict(bonus=(12728,)),
        dict(enchant=254),
        dict(enchant=15, bonus=(12729,)),
        dict(enchant=1892, suffix=1860),
        dict(suffix=672),
    ]
    for kw in cases:
        key, link = forever_key(727, **kw), forever_link(727, **kw)
        assert variant_of(key) == variant_of(link), kw
        assert hash(variant_of(key)) == hash(variant_of(link))
        assert variant_token(variant_of(key)) == variant_token(variant_of(link))
    # modifiers on one side only do not matter; neither does the link's level
    modded = forever_key(727, bonus=(12911,), mods=((28, 5247),))
    assert variant_of(modded) == variant_of(forever_link(727, bonus=(12911,)))
    assert variant_of(forever_link(727, bonus=(12911,), level=58)) == variant_of(
        forever_link(727, bonus=(12911,), level=60))
    # the live links of the existing fixtures against their v4keys
    pairs = [(L_BONUS, 'i4566@1:12918', (4566, None, None, (12918,))),
             (L_LEGGING, 'i15117?1191', (15117, None, 1191, ())),
             (L_TUNIC, 'i2817:15', (2817, 15, None, ())),
             (L_SHIRT, 'i148', (148, None, None, ())),
             ('|Hitem:2817:0:0:0:0:0:0:0:60|h[x]|h', 'i2817', (2817, None, None, ())),
             ('item:4566::::::::16:1490:::1:12918', 'i4566@1:12918',
              (4566, None, None, (12918,)))]
    for text, key, fields in pairs:
        assert variant_of(text) == variant_of(key) == Variant(*fields), (text, key)


def test_identity_ignores_modifiers_gems_but_not_enchant_suffix_or_bonus():
    base = [variant_of(k) for k in ('i10300A1:28:5247', 'i10300A1:28:9999', 'i10300')]
    assert base[0] == base[1] == base[2] == Variant(10300, None, None, ())
    assert all(v.is_base for v in base)
    distinct = [variant_of(k) for k in
                ('i10300:254', 'i10300?672', 'i10300@1:12728', 'i10300@1:12729')]
    assert len(set(distinct)) == 4 and base[0] not in distinct
    assert not any(v.is_base for v in distinct)
    # same number, three different fields: three different variants and tokens
    trio = [variant_of(k) for k in ('i727?12728', 'i727@1:12728', 'i727:12728')]
    assert len(set(trio)) == 3
    assert len({variant_token(v) for v in trio}) == 3


def test_variant_of_enchant_suffix_and_bonus_each_distinguish():
    keys = ['i10421', 'i10421:254', 'i4564?672', 'i4564?670', 'i727@1:12728',
            'i727@1:12729', 'i727@2:12728:12729']
    assert len({variant_of(k) for k in keys}) == 7


def test_variant_of_era_link_and_key_agree_on_suffix():
    link = '|Hitem:4564::::::672|h[Some Weapon of the Bear]|h'
    assert variant_of('i4564?672') == variant_of(link) == Variant(4564, None, 672, ())


def test_variant_bonus_order_is_not_identity():
    """R2: two writings of one roll are one market; the key keeps the order written."""
    a = variant_of(forever_key(9999, bonus=(12, 11)))
    b = variant_of(forever_key(9999, bonus=(11, 12)))
    assert a == b
    assert variant_token(a) == variant_token(b) == '9999b11.12'
    assert parse_key(forever_key(9999, bonus=(12, 11))).bonus_ids == (12, 11)
    assert parse_link(forever_link(9999, bonus=(12, 11))).bonus_ids == (12, 11)
    assert variant_of(forever_link(9999, bonus=(12, 11))) == a


def test_variant_of_reads_a_bare_item_string():
    assert variant_of('item:727::::::::60::::1:12728') == variant_of('i727@1:12728')
    assert variant_of('item:2770::::::::13::::::::::').is_base
    assert variant_of('item:2770::::::::13::::::::::') == Variant(2770, None, None, ())


@pytest.mark.parametrize('bad', [
    None, '', 'hello', '|Hspell:133|h[Fireball]|h', 'Hitem:abc|h', '[Guild] only text',
])
def test_variant_of_non_item_input_is_none(bad):
    assert variant_of(bad) is None


# ── D2: the canonical text token (R4) ─────────────────────────────────────────────
def test_variant_token_exact_strings():
    assert variant_token(Variant(2770, None, None, ())) == '2770'
    assert variant_token(Variant(727, None, None, (12728,))) == '727b12728'
    assert variant_token(Variant(10421, 254, None, ())) == '10421e254'
    assert variant_token(Variant(14090, 15, None, (12729,))) == '14090e15b12729'
    assert variant_token(Variant(10057, 1892, 1860, ())) == '10057e1892s1860'
    assert variant_token(Variant(4564, None, 672, ())) == '4564s672'
    assert variant_token(Variant(9999, None, None, (11, 12))) == '9999b11.12'


def test_variant_token_round_trips_distinct_and_attribute_safe():
    variants = [
        Variant(727, None, None, ()), Variant(727, None, None, (12728,)),
        Variant(727, None, None, (12728, 12729)), Variant(727, 254, None, ()),
        Variant(727, None, 254, ()), Variant(727, 15, None, (12729,)),
        Variant(10057, 1892, 1860, ()), Variant(15258, None, None, (12911,)),
        Variant(10001, None, None, ()),
    ]
    tokens = [variant_token(v) for v in variants]
    assert len(set(tokens)) == len(variants)
    for v, t in zip(variants, tokens):
        assert parse_variant_token(t) == v
        assert variant_token(v) == t
        assert re.fullmatch(r'[0-9a-z.]+', t)
    assert parse_variant_token('727b12728') == Variant(727, None, None, (12728,))


@pytest.mark.parametrize('bad', [
    None, '', ' ', 'abc', '__more__', '0', '-5', '::x',
    '792::Prairie Ring of the Tiger', '15258::Divine Warblade of the Physician',
    '727b12.11', '727b12.12', '727B12728', '727b12728 x', ' 727', '727b', '727e0',
    'e254', '727s', '727s1e2', '727b0', '727bx', '0b12728',
])
def test_parse_variant_token_rejects_everything_else(bad):
    assert parse_variant_token(bad) is None


# ── D1: the real compressor agrees with the decoder ───────────────────────────────
def test_key_roundtrips_through_real_ironledger_market_compression():
    """Boot the real Ironledger_Market, scan rows whose links carry each shape, and decode
    the v4keys it wrote: each equals the identity `variant_of` reads off the link."""
    from tests.ironledger_market_mock import (boot_ironledger_market, last_scan,
                                          replicate_row, request_and_answer,
                                          stage_replicate_rows)
    kws = [
        (727, dict(bonus=(12728,))),
        (14090, dict(enchant=15, bonus=(12729,))),
        (10300, dict(mods=((28, 5247),))),
        (10057, dict(enchant=1892, suffix=1860)),
        (10001, dict()),
        (4564, dict(suffix=672)),
        (10421, dict(enchant=254)),
    ]
    links = [forever_link(i, **kw) for i, kw in kws]
    a = boot_ironledger_market()
    stage_replicate_rows(a, [replicate_row(i, item_link=l, buyout=10)
                             for (i, _), l in zip(kws, links)])
    request_and_answer(a)
    written = [tok.split('!')[0] for tok in last_scan(a)['data'].split()]
    assert sorted(written) == sorted(forever_key(i, **kw) for i, kw in kws)
    for (i, kw), link in zip(kws, links):
        key = forever_key(i, **kw)
        assert key in written
        assert variant_of(key) == variant_of(link)
    base = next(k for k in written if k.startswith('i10300'))
    assert variant_of(base).is_base
