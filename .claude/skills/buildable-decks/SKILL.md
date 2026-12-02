---
name: buildable-decks
description: Find which commander decks can be built from the owned card collection, ranked by EDHREC recommendations, and optionally draft a 100-card config for one. Use when the user asks what decks they can build, which commanders their collection supports, what to build next, or how much of a commander's EDHREC list they own.
---

# Buildable Decks

Ranks every owned commander by how much of its EDHREC recommended card pool the user already owns and has free, then hands off to the normal config → validate → build pipeline in `AGENTS.md`.

## 1. Refresh data

Run from the repo root. Always sync the collection; refresh Scryfall bulk data only when `data/scryfall/default-cards.meta.json` `updated_at` is more than 7 days old or the ranking warns about many unknown cards.

```bash
python3 ./scripts/fetch_owned_cards.py
# only if stale:
python3 ./scripts/update_bulk_cache.py && python3 ./scripts/build_bulk_index.py
```

## 2. Rank commanders

```bash
python3 ./scripts/find_buildable_commanders.py --top 30
```

- First run fetches EDHREC for every commander (~0.6s each, several minutes); run it in the background. Later runs use the 21-day cache in `data/edhrec/`.
- Cards in `decks/*.txt` are treated as in use. Pass `--include-deck-cards` if the user says they're willing to pull from built decks.
- Full results land in `tmp/buildable_commanders.csv`.

Columns:
- `Cover`: share of the commander's EDHREC recommendations owned, weighted by inclusion rate + positive synergy. The primary ranking signal.
- `Owned`: owned / total recommended cards.
- `HiSyn`: owned cards with synergy ≥ 0.30 (cards that are specifically good with this commander, not generic staples). Low HiSyn with high Cover means "owns the staples, not the theme".
- `Decks`: EDHREC sample size. Below 25 is ranked last; treat as unreliable.
- `Short`: deck-rule categories (ramp/draw/interaction/wrath) below the `AGENTS.md` minimums in the free pool, from rough oracle-text matching.

## 3. Present results

Show a short table of the top ~10, favoring a mix of high `Cover` and high `HiSyn`. Include colors, EDHREC theme tags, and one line on why each stands out. Call out commanders already built in `decks/` so they aren't recommended twice. Don't call anything "ready to play"; it's a starting pool.

## 4. Drill into a pick (when the user chooses one)

```bash
python3 ./scripts/find_buildable_commanders.py --commander "<Commander Name>"
```

This prints top owned recommendations plus missing cards ≤ $1, and writes `tmp/<commander>_edhrec.csv`. Then build a config following `AGENTS.md`:

1. Start from owned recommendations sorted by inclusion + synergy; apply the mana-value rules in `AGENTS.md` to on-theme cards.
2. Fill ramp (10 + 2 explosive), card advantage (12), interaction (10), wrath (2) and lands (38, basics per the color-count rule) from owned cards first. Basics are plentiful, so assume available.
3. Suggest missing cards only where an owned option is clearly weak, respecting the price tiers, in a table with the reason for each.
4. Write `<commander_slug>_config.json` with `decklist`, `adds` (cards not owned), `cut_reasons` (empty), category lists, and `have_physical` (owned cards in the list; check with `fetch_owned_cards.py --no-sync --lookup`).
5. Validate, build, and export per `AGENTS.md`:

```bash
python3 ./scripts/validate_deck_config.py <commander_slug>_config.json
python3 ./scripts/build_deck_csv.py <commander_slug>.csv <commander_slug>_config.json
uv run --script ./scripts/export_to_sheets.py decks/<commander_slug>.csv <commander_slug>.xlsx <commander_slug>.txt
```

Once exported, the new `decks/*.txt` marks those cards as in use for future rankings.

## Notes

- EDHREC's JSON endpoint (`json.edhrec.com/pages/commanders/<slug>.json`) is undocumented and may change. If most commanders come back without data, check one slug manually before assuming a code bug.
- Slugs are derived from the front-face name; a few commanders may 404 and simply rank without EDHREC data.
