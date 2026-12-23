# 0011. The Professions panes

- **Status:** Accepted (D6 amended in place 2026-12-21, #99; D3 and D5 amended by ADR 0014: milestone
  markers and groups)
- **Date:** 2026-12-21
- **Deciders:** the operator (2026-12-21, in chat, picking for #81: "the recipe icon is the spell's own
  icon; its hover shows the spell tooltip, with reagents; alternatives are listed compactly under the
  main step: the two icons, the name and its marks, with details on hover, so the pane does not scroll;
  the shopping list keeps counting only the preferred recipe; the stacked alternatives replace the
  'N alternatives' label"; for #82: "'(not trained)' moves to the picker button; the arrow goes, and the
  current step is shown by selection, with the steps above it muted; colours come from the current
  skill, with `ironledger` exporting every recipe's minimum skill; a star marks unlearned recipes; the
  row hover shows the spell tooltip"; for #83: "the Item column gets its own item tooltip, and 'Held
  by' stays separate"), Claude Code
- **Amended:** D6, in place, 2026-12-21, by the operator in chat (#99): a recipe's minimum skill comes
  from its real sources, the trainer's required skill (`trainer.skill`) for a trainer recipe and the
  teaching item's `required_rank` for an item-taught one; the client's `SkillLineAbility.MinSkillLineRank`
  is not used at all; a recipe learned both from a trainer and from one or more items needs the lowest
  of those values
- **Amends:** Ironledger ADR 0688 D1, D2 and D4; this repository's ADR 0010 D2.1, D2.2 and D3.2
- **Issue:** #81, #82, #83, #99

## Context

`Ironledger_Professions` (ADR 0010) lays its window out as the client's crafting window (Ironledger ADR
0688): the route's steps on the left, the selected step's details top right, the shopping list below
them. Playing it, the operator asked for three changes.

- **The details pane (#81)** shows the product's icon only, and the step's alternatives as one gold
  "N alternatives" label whose hover lists their names. The recipe has no icon, and neither icon has
  a tooltip.
- **The recipe list (#82)** repeats the picker's `Leatherworking (104)` on the line below it, and
  marks the current step with an arrow. It colours each step at the step's own start, so every step
  ahead reads orange, even one the character can't learn yet. Hovering a row shows nothing.
- **The shopping list (#83)** has no tooltip on its items. Its Have column's hover names who holds
  what (ADR 0010 D4.3).

The client's own crafting window colours each recipe from the character's current skill, and shows a
recipe's tooltip on hover. A recipe the skill can't learn yet is not drawn there at all. A route has
to show those steps, so this decision draws them in the client's red.

What `Routes.lua` carries toward a recipe's minimum skill (ADR 0010 D2.1) is a trainer's required skill
for 49 of the 228 guide spells, and a teaching item for 87. The item's own required rank is in
`ironledger`'s game data (`craft_teaching_item.required_rank`, from the client's `ItemSparse`), but not
in `recipes.json`. The client's `SkillLineAbility.MinSkillLineRank` looks like the number, but it is
not: on Forever (build 1.60.1.71542) it is 1 on 2,805 of the 2,821 craft rows. Brown Linen Pants reads
1 though its trainer needs 25, and Enchant Bracer - Superior Spirit reads 1 though its teaching item
needs Enchanting 270. Coarse Sharpening Stone reads 75, above its own yellow threshold of 40.

## Options Considered

The operator picked from these on 2026-12-21.

- **The recipe icon:** the spell's own icon (chosen), or the icon of the item that teaches it, which a
  trainer recipe doesn't have.
- **The recipe icon's tooltip:** the spell's, which lists its reagents (chosen), or the teaching
  item's.
- **The alternatives:** compact rows, with details on hover, so the pane doesn't scroll (chosen); or
  the main step's whole block repeated for each one, crafts and reagents included, in a scrolling pane.
- **The duplicated head:** "(not trained)" moves to the picker button (chosen), or is dropped.
- **The current step, once the arrow goes:** shown by the selection, which opens on it, with the steps
  above it muted (chosen); or by another mark.
- **"Too low to learn":** below the recipe's minimum skill, exported for every recipe (chosen; D6 as
  amended exports it wherever a trainer or a teaching item states it); or below its yellow threshold,
  which is wrong for an orange recipe.
- **The shopping list's hover:** an item tooltip on the Item column, with "Held by" left on Have
  (chosen); or the holders folded into the item tooltip.

## Decision

**D1. The head** (amends 0688 D1). The window draws no head line under the picker. The picker button
reads `Name (rank)`, or `Name (not trained)` for an untrained profession, as each row of its menu
does.

**D2. Each step's colour is the client's difficulty at the character's current skill** (amends 0688 D2
and 0010 D3.2). For a step not done, by its recipe:

1. **red** (the client's `RED_FONT_COLOR`) while the skill is below the recipe's minimum skill;
2. otherwise orange, yellow, green or grey at the current skill, by the recipe's trivial levels
   (Ironledger ADR 0492 D3's thresholds, as today);
3. grey when the recipe's trivial levels are unknown.

A recipe whose minimum skill is unknown is never red. The skill-up icon follows the colour: orange
`Professions-Icon-Skill-High`, yellow `-Medium`, green `-Low`, and none for red or grey. A done step is
muted, as today. The colours change as the skill does, since the window redraws on every skill change.

**D3. The recipe list's rows** (amends 0688 D2 and 0010 D3.2).

1. No arrow marks the current step. The window opens with the current step selected (it is the first
   step not done), and the steps above it are muted.
2. A gold star, the client's raid-target star, marks a recipe the character hasn't learned, where the
   arrow was. A done step has none.
3. Hovering a row shows the recipe's spell tooltip (`GameTooltip:SetSpellByID`), beside the hover
   highlight.

**D4. The details pane** (amends 0688 D4).

1. **Two icons, 40 square:** the recipe's spell icon (`C_Spell.GetSpellInfo(id).iconID`) at the left,
   then the product's item icon. Hovering the first shows the spell's tooltip, and hovering the second
   the product's item tooltip (`GameTooltip:SetItemByID`). An icon the client can't answer isn't drawn.
2. **Beside them**, as today: the recipe's name in the product's quality colour, the mark line, and
   how an unlearned recipe is learned.
3. **`Crafts: ~N` and `Can craft N now`** share one line (ruling, Claude Code: the line that held
   "Can craft" is what lets the alternatives fit).
4. **The reagent slots**, as today.
5. **The alternatives**, in preference order (ADR 0010 D1.2), under the gold heading `Alternatives`,
   two to a row, each 20 high: the recipe's spell icon and the product's icon, 18 square, each with
   its tooltip as in 1, then the recipe's name in its D2 colour, with D3.2's star when it isn't
   learned. Hovering the name shows the alternative's details: its name, its colour ranges over the
   step's range with their skill-up chances, `Known` or how it is learned, its expected crafts over
   the step's range, and its reagents as `have/need` against the account's holdings. There is no "N
   alternatives" label. The shopping list counts the step's own recipe only, as today (ADR 0010 D5.1).
6. **The pane is 300 high, and the shopping list starts below it** (ruling, Claude Code: the route
   with the most to show, Blacksmithing at 245, has six reagents and five alternatives, and needs 300
   to show them without scrolling. The shopping list keeps scrolling, as it does today).

**D5. The shopping list's Item column** shows each item's tooltip on hover (`GameTooltip:SetItemByID`).
The Have column keeps its own hover, the characters who hold the item (ADR 0010 D4.3).

**D6. The minimum skill is in the data** (amends 0010 D2.1 and D2.2; amended 2026-12-21, #99). Each
spell in `recipes.json`, and so in `Routes.lua`, carries `min_skill`, as `ironledger`'s export writes it
(ironledger #201). It is the lowest skill any way of learning the recipe asks:

1. a trainer recipe's trainer's required skill, the `trainer.skill` the export already writes;
2. each teaching item's required rank (`craft_teaching_item.required_rank`).

A way that states no skill doesn't count. A recipe a trainer and one or more items all teach needs the
lowest of their values (the operator's ruling, 2026-12-21, in chat). A recipe neither way states a skill for (one granted with the
profession, or a trainer recipe whose skill isn't known yet) has no `min_skill`, and neither has one
whose lowest is 0, which asks no skill. The client's `SkillLineAbility.MinSkillLineRank` is never
read. The addon reads `min_skill` alone; it doesn't work the number out itself. (Amended in place
2026-12-21, by the operator in chat, #99: D6 first took `min_skill` from `MinSkillLineRank`, which on
Forever is 1 on almost every craft.)

## Consequences

- The window reads the way the client's crafting window does: a recipe's colour says what a craft
  does at the character's skill now, and a red one says it can't be learned yet.
- Each recipe and item the window names has the client's own tooltip.
- A step's alternatives can be compared at a glance, without a click.
- Until a `recipes.json` exported with `min_skill` is committed here, no step is drawn red. That needs
  `ironledger`'s export with #201, run on the craft tables its `crafts` host step writes into its game
  data, then the export into this repository and a render of `Routes.lua`.
- A recipe whose trainer's skill isn't known yet is never red, until a trainer capture or the Warcraft
  Tavern list gives the skill and the export runs again. In today's `recipes.json`, 49 of the 228 guide
  spells have a trainer's skill and 87 a teaching item, none both, so at most 136 can have a minimum
  skill.
- The shopping list is 30 pixels shorter, and scrolls a little sooner.

## Implementation impact

- **ironledger-addons** (this repository):
  - `addons/Ironledger_Professions/Ironledger_Professions.lua`: the head, the picker's label, the
    colours, the rows' star and tooltip, the details pane's icons, line and alternatives, its height,
    and the shopping list's item tooltip.
  - `scripts/render-professions-routes` keeps each spell's `min_skill`.
  - `data/professions/recipes.json` and `Routes.lua`, once exported with `min_skill`.
  - `tests/wow_addon_harness.py`: `GameTooltip:SetSpellByID` and `SetItemByID`.
  - Specs: `tests/addons/professions/test_panes_0011.py`, and the render's. The specs of ADR 0010 that
    read the head, the arrow and the alternatives label follow D1, D3 and D4.
- **ironledger**: the `min_skill` export (ironledger #201), from the trainer terms and the teaching
  items' ranks, with the craft tables read from its game data (`game.db`).
