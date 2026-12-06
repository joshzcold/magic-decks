---
name: buildable-decks
description: Find which commander decks can be built from the owned card collection, ranked by EDHREC recommendations and owned on-theme cards, with the cost to finish each, and optionally draft a 100-card config for one. Use when the user asks what decks they can build, which commanders their collection supports, what to build next, which popular commanders they could buy into, what a deck would cost to finish, or how much of a commander's EDHREC list they own.
---

# Buildable Decks

Ranks every owned commander by how much of its EDHREC recommended card pool, and of its theme, the user already owns and has free, then hands off to the normal config → validate → build pipeline in `AGENTS.md`.

## 1. Refresh data

Run from the repo root. The collection is a Mythic Tools CSV export at `collection/collection.csv` (git ignored); if it's missing or the user mentions new cards, ask them to re-export it from Mythic Tools. Check its state and any over-committed cards first:

```bash
python3 ./scripts/collection.py
```

If it warns that an active deck looks entered into the collection twice (most of its cards have an extra row with a blank purchase price), its cards falsely count as free and inflate the ranking. Tell the user which decks, ask them to delete the duplicates in Mythic Tools and re-export. Until they do, rank against a cleaned copy and pass the same `--collection` to every script, including `deck.py`:

```bash
python3 ./scripts/collection.py --write-clean tmp/collection_clean.csv
python3 ./scripts/find_buildable_commanders.py --collection tmp/collection_clean.csv --top 30
```

Refresh Scryfall bulk data only when `data/scryfall/default-cards.meta.json` `updated_at` is more than 7 days old or the ranking warns about many unknown cards:

```bash
python3 ./scripts/update_bulk_cache.py && python3 ./scripts/build_bulk_index.py
```

## 2. Rank commanders

```bash
python3 ./scripts/find_buildable_commanders.py --top 30
```

- First run fetches EDHREC for every commander (~0.6s each, several minutes); run it in the background. Later runs use the 21-day cache in `data/edhrec/`.
- Cards in active decks (`decks/<name>/deck.txt`) are taken out of the collection; only spare copies count. Pass `--include-deck-cards` only if the user says they're willing to pull from built decks.
- Commanders whose owned copy came from a Commander precon set are skipped: the user already owns that precon's cards, so the pool is inflated. Pass `--include-precon` only if the user asks for them. Precon detection uses `data/scryfall/set-types.json` from `build_bulk_index.py`.
- EDHREC is a guide, not a one-to-one list. Each commander gets a theme profile (creature types, keywords, card types and rules-text mechanics carried by its high-synergy cards), and owned cards that fit the profile count even when EDHREC doesn't list them.
- Only one-to-one card conflicts with active decks matter. A commander whose theme overlaps an existing deck is fine to recommend; don't filter by theme.
- `--sort coverage` or `--sort theme` change the order; the default is `fit`.
- Full results land in `tmp/buildable_commanders.csv`.

### Popular commanders to buy

```bash
python3 ./scripts/find_buildable_commanders.py --popular --cost --top 30 --output tmp/popular_commanders.csv
```

`--popular` ranks EDHREC's top commanders for the past two years (`year`) and month (`--popular year,month,week` to choose) whether or not they're owned, scored against free cards. `--popular-count 300` takes more than the default 100 per period by following EDHREC's paged lists; each new commander costs two page fetches on the first run. Precon commanders aren't skipped here: an owned precon commander scores high because the rest of its precon is owned, so say so when one tops the list. Expect `Cover` around 30–50% versus 50–70% for owned commanders; popular decks lean on staples the user doesn't own.

### Cost to finish

`--cost` fetches each commander's EDHREC average deck (`data/edhrec/average/`, same 21-day cache) and prices every non-basic card without a free copy, commander included, from the bulk index. The first run fetches one page per commander. `--budget 100` keeps commanders whose cost without cards over $5 fits the budget, and `--sort cost` lists the cheapest first; both imply `--cost`. `--commander` always prints the cost and each card over $5.

The user's budget for a new deck is about $100. Cards over $5 are fine when their impact justifies it: recommend which to keep (engines, payoffs) and which to drop first (fetch and shock lands, generic staples with cheap substitutes). Prices are one printing per card, not always the cheapest, so totals run a little high.

Columns:
- `Fit`: half `Cover`, half `Theme` (capped at 40 cards). The default ranking.
- `Cover`: share of the commander's EDHREC recommendations owned, weighted by inclusion rate + positive synergy. Measures how close a stock EDHREC build is.
- `Theme`: free in-color cards that score at least as on-theme as the commander's typical top synergy cards. About 30–40 is enough for a deck's on-theme slots.
- `OffList`: how many `Theme` cards aren't on EDHREC's list at all. These are the similar-enough cards an exact match misses.
- `HiSyn`: owned EDHREC cards with synergy ≥ 0.30.
- `Decks`: EDHREC sample size. Below 25 is ranked last; treat as unreliable.
- `Short`: deck-rule categories (ramp/draw/interaction/wrath) below the minimums in the free pool, from rough oracle-text matching.
- `Theme profile`: the strongest theme features, to sanity check what the theme score is matching.
- `Own`, `$Cmd` (`--popular`): whether the commander is free (`pre` for a precon copy) and its price.
- `Buy`, `Cost`, `>$5`, `w/o>$5` (`--cost`): cards to buy for the average deck, its total, how many of those cost over $5, and the total without them. The CSV adds `expensive`, the cards over $5 with prices.

## 3. Present results

Show a short table of the top ~10, ranked by `Fit`, with `Cover`, `Theme`, `HiSyn` and, when the user cares about price, `Cost` and `w/o>$5` against the $100 budget. Low `Cover` with high `Theme` means a non-stock build from owned look-alikes; high `Cover` with low `Theme` means the user owns the staples but not the theme. Include colors, EDHREC theme tags, and one line on why each stands out. Call out commanders already used in an active deck in `decks/` unless a spare copy is free. Don't call anything "ready to play"; it's a starting pool.

## 4. Drill into a pick (when the user chooses one)

```bash
python3 ./scripts/find_buildable_commanders.py --commander "<Commander Name>"
```

This prints the theme profile, top owned recommendations, owned on-theme cards EDHREC doesn't list, and missing cards ≤ $1. It writes `tmp/<commander>_edhrec.csv`, where off-list matches have `Section` "Theme match" and every row has a `Theme` score. Then build a config following `AGENTS.md`:

1. Start from owned recommendations sorted by inclusion + synergy, then fill on-theme slots with the "Theme match" cards before buying anything. Read each one: the theme score matches features, not card quality. Apply the mana-value rules in `AGENTS.md` to on-theme cards.
2. Fill ramp (10 + 2 explosive), card advantage (12), interaction (10), wrath (2) and lands (38, basics per the color-count rule) from owned cards first. Basics are plentiful, so assume available.
3. Suggest missing cards only where an owned option is clearly weak, respecting the price tiers, in a table with the reason for each.
4. Write `<commander_slug>_config.json` with `decklist`, `cut_reasons` (empty) and the category lists. Don't record ownership in it.
5. Build the buy and pull lists per `AGENTS.md`:

```bash
python3 ./scripts/deck.py <commander_slug>_config.json
```

Report the buy total and the most expensive buys from its output. Outputs land in `builds/<commander_slug>/`. Don't copy the `.txt` into `decks/<name>/deck.txt` yourself; that marks the deck as physically built and takes its cards out of the collection. Tell the user to do it (or offer to) once they've assembled the deck.

## Notes

- EDHREC's JSON endpoint (`json.edhrec.com/pages/commanders/<slug>.json`) is undocumented and may change. If most commanders come back without data, check one slug manually before assuming a code bug.
- Slugs are derived from the front-face name; a few commanders may 404 and simply rank without EDHREC data.
