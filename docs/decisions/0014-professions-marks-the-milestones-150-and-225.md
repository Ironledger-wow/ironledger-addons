# 0014. Professions marks the milestones 150 and 225

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** the operator (2026-12-22, ruling on #17: markers in both panes, and the shopping list
  grouped by milestone with the marker as each group's heading), Claude Code
- **Amends:** ADR 0010 D5.1; ADR 0011 D3 and D5
- **Issue:** #17

## Context

`Ironledger_Professions` shows a route from the character's skill to 300 (ADR 0010). The operator wants
to keep that, with 150 and 225 marked in the recipe list and in the shopping list. Those are the ranks
where a profession stops until a trainer raises it: the skill caps captured from the client on Forever
are 75, 150 and 225, on the same scale for every profession.

The recipe list is in skill order, so a marker can stand between two steps. The shopping list is not:
it gives one line per item for the whole route, so no place in it means 150. Three shipped steps also
cross a milestone: Blacksmithing 140 to 175, Engineering 215 to 238 and Leatherworking 205 to 235.

## Options Considered

- **A: group the shopping list by milestone (chosen).** An item needed in two groups is on a line in
  each, with that group's amount.
- **B: keep one line per item and mark where each is first needed.** The amounts would still be for the
  whole route, so it wouldn't say what to buy to reach 150.
- **For a crossing step: divide its crafts at the milestone (chosen),** or count the whole step toward
  one side, which would overstate or understate what the milestone needs.

## Decision

**D1. The recipe list** has a marker line at 150 and at 225, reading the number between two rules.

1. It stands above the first step that starts at or past the milestone. A step that crosses the
   milestone stays whole, above the line.
2. It is not a step: it can't be selected and has no tooltip.
3. Once the skill reaches the milestone its marker is muted, as the done steps are.
4. A route with no step before a milestone, or none from it on, has no marker there.

**D2. The shopping list** is one group per milestone, headed `To 150`, `To 225` and `To 300` (the last
is the route's own end).

1. Each group holds what the steps up to its milestone still need, in route order of first need. A
   milestone already reached has no group, and neither has one that needs nothing.
2. A step that crosses a milestone has its expected crafts divided there. The later group takes the
   rest of the step's number, so the groups add up to what the route needs as a whole.
3. What the account holds counts once, toward the earliest group that needs it. A group's Have is what
   the groups above it leave. The Have hover still names every holder, and adds `Counted above: N` when
   groups above already count some.
4. An item name too long for its column wraps, and the lines below move down.

**D3. 75 is not marked.** The operator asked for 150 and 225.

The selected step's details are unchanged: a reagent there still shows everything the account holds.

## Consequences

- A player can shop for the next milestone alone.
- The list is longer: an item needed throughout has up to three lines. It scrolls, as it did.

## Implementation impact

- `addons/Ironledger_Professions/Ironledger_Professions.lua`: `ComputeView`'s `shopping` becomes groups
  and it gains `milestones`; the recipe list and the shopping list draw them.
- Specs: `tests/addons/professions/test_milestones_17.py`; the specs that read the shopping list read
  its groups.
