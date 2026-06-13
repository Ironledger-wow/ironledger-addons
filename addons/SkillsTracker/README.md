# SkillsTracker

First-party WoW Classic Era addon (ADR
[0031](../../docs/decisions/0031-skills-tracker-addon.md)). It snapshots each
character's **professions + skill ranks** into account-wide SavedVariables on
`PLAYER_LOGIN` and `SKILL_LINES_CHANGED`, so the research pipeline knows which
characters can actually make a `craft_and_sell` play.

This addon **captures** only. Using the data to gate/annotate strategy signals
(ADR 0026) is a separate follow-up ADR.

## Install (manual)

Symlink (preferred — edits here go live on `/reload`) or copy this folder into the
client's AddOns directory, then log each character in once:

```sh
ln -s "$PWD/addons/SkillsTracker" \
  "~/.wine/drive_c/Program Files (x86)/World of Warcraft/_classic_era_/Interface/AddOns/SkillsTracker"
```

A character contributes data only after it has logged in since install.

## Ingest

WoW writes `SavedVariables/SkillsTracker.lua` on logout/`/reload`. Pull it into the
SQLite system of record (path is `[paths] skills_savedvars` in `config.toml`):

```sh
python -m app.ingest_skills      # or: wow-ingest-skills
```

Latest snapshot wins; re-running is idempotent. Lands in the `character` and
`character_skill` tables.
