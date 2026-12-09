# Magic The Gathering Deck Building

Here is my guide for building a good magic the gathering commander deck.

When building or improving a deck we should use the local Scryfall bulk cache to look up card data and the Scryfall search tools for additions.

## Collection and Active Decks

Card ownership is tracked in **Mythic Tools**.

- **Collection:** export from Mythic Tools as CSV to `collection/collection.csv` (git ignored). It includes every card owned, including those sleeved in decks.
- **Active decks:** `decks/<name>/deck.txt`, one folder per deck that is physically built, with the list in `<qty> <name>` or `<qty> <name> (SET) <number>` format. Commanders (both, for partners) are tagged with Archidekt's category syntax, `1 Yurlok of Scorch Thrash [Commander]`.

**Every card in a `decks/<name>/deck.txt` is taken out of the collection.** A card is only free for a new deck or addition when owned copies exceed copies used across all active decks. Apply this everywhere in deck building: when suggesting cards, deciding what to buy, and calling something "owned". When rebuilding an existing active deck, its own `decks/<name>/deck.txt` is excluded so it doesn't conflict with itself.

```bash
python3 ./scripts/collection.py                       # totals, per-deck missing cards, over-committed cards
python3 ./scripts/collection.py --lookup "Sol Ring"   # owned / in which decks / free
python3 ./scripts/collection.py --write-clean tmp/collection_clean.csv  # copy without double-entered deck rows
```

`collection.py` warns when an active deck looks entered into the collection twice (an extra blank-purchase-price row for most of its cards), which makes its cards look free. Fix the export in Mythic Tools, or pass `--collection tmp/collection_clean.csv` to `collection.py`, `find_buildable_commanders.py` and `deck.py` until then.

All scripts share this logic through `scripts/collection.py`. The config-to-deck link is by name: `<name>_config.json` ↔ `decks/<name>/deck.txt` (override with `--deck`).

## Finding Buildable Commanders

Use the `buildable-decks` skill, or run the ranking directly:

```bash
python3 ./scripts/find_buildable_commanders.py --top 30
python3 ./scripts/find_buildable_commanders.py --commander "Baird, Argivian Recruiter"
python3 ./scripts/find_buildable_commanders.py --cost --budget 100 --sort cost   # cost to finish EDHREC's average deck
python3 ./scripts/find_buildable_commanders.py --popular --cost                  # EDHREC's top commanders, owned or not
```

The ranking scores every owned commander by how much of its EDHREC recommended list (weighted by inclusion rate and synergy) you own and have free, and by how many free cards fit its theme even when EDHREC doesn't list them. Commanders owned from a Commander precon are skipped unless `--include-precon` is passed. Cards in active decks count as in use unless `--include-deck-cards` is passed. EDHREC responses are cached in `data/edhrec/` for 21 days. The `--commander` report writes `tmp/<commander>_edhrec.csv` with owned and missing recommendations, plus owned on-theme cards EDHREC doesn't list.

## Import

When given a url like this `https://scryfall.com/@joshzcold/decks/0f887feb-e05f-4d87-8ebc-45fd0e3d799b`

export as a full csv so we can gather as much information needed when creating our csv as an export.

```bash
mkdir -p tmp
python3 ./scripts/fetch_deck_csv.py "https://scryfall.com/@joshzcold/decks/<deck-id>" tmp/<deckname>.csv
```

## Scryfall Bulk Data

Card data comes from a local Scryfall bulk cache. Refresh it before building if it's more than a week old:

```bash
python3 ./scripts/update_bulk_cache.py
python3 ./scripts/build_bulk_index.py
```

Scryfall serves bulk data as gzipped JSONL; the cache keeps only the latest download (pass `--keep-old` to keep previous files). The index includes `type_line`, `color_identity`, `mana_cost`, `keywords`, `commander_legal` and `edhrec_rank` in addition to price and oracle text. To register a bulk file you already downloaded: `python3 ./scripts/update_bulk_cache.py --local /path/to/default-cards.json`.

## Deck Goals

Each active deck folder can have a `goal.md` next to its `deck.txt` describing what the deck is supposed to do: its plan, how it wins, what a card needs to earn a slot, and what to avoid. Read it before suggesting any swap for that deck; every cut and add should be justified against it. If a deck has no `goal.md`, draft one from the list and confirm it with the user before suggesting swaps.

EDHREC is a source of candidates, not a reason. A swap needs a concrete reason tied to the deck's goal and its other cards.

## Deck Config

Each deck in progress is a `<deckname>_config.json`:

- `decklist`: list of objects with `name` and `count` (exact Scryfall names)
- `cut_reasons`: mapping of card name to cut reason; cut cards stay in `decklist` for the record
- `lands`, `ramp`, `card_advantage`, `interaction`, `wrath`: card lists for deck rules

Ownership is never written into the config. What to buy, what to pull, and what changed versus the active deck are all computed from `collection/` and `decks/`.

## Validation

```bash
python3 ./scripts/validate_deck_config.py <deckname>_config.json
```

This checks:
- Active card count == 100
- Category minimums met (lands 38, ramp 10, card_advantage 12, interaction 10, wrath 2)
- No duplicate entries in category lists
- All cut_reasons and category list cards exist in decklist

`deck.py` runs the same validation first, so this is only needed on its own while iterating.

## Build: Buy and Pull Lists

```bash
python3 ./scripts/deck.py <deckname>_config.json
```

Validates the config, then writes `builds/<deckname>/`:

| File | Contents |
| --- | --- |
| `deck.txt` | Final 100 cards as `<qty> <name>`, for import into Mythic Tools |
| `buy.txt` | Cards with no free copy in the collection, with live prices and a total |
| `pull.txt` | Owned cards to take from the collection, with set/collector number and container. When rebuilding an active deck, also lists cards to remove and put back |
| `deck.csv` | Review table: status (owned / buy / partial / in deck / cut), category, cut reason, mana value, price, type, rules text |

For a checkbox pull list sorted the way the collection is stored (bulk by non-basic lands, commons by color, legendaries, uncommon and better by type), run the deck-view skill's `pull_list.py` after `deck.py`.

Live prices are fetched only for cards to buy; `--no-live-prices` uses bulk index prices. Use `--deck <name>` when the config name doesn't match its `decks/<name>/deck.txt`.

Once the deck is physically assembled, import `deck.txt` into Mythic Tools and save the list as `decks/<deckname>/deck.txt` so its cards count as taken. Never put a draft in `decks/`.

## Price

We generally want to keep below 1$ however for cards that change the game we can extend price.


| Price | Rule |
| --- | --- |
|<=1$ | General cards that build up the majority of the deck|
|>=1$ | Should provide interesting value over normal card draw, ramp or interaction|
|>5$| Should be super valuable to a game. Can win the game in the right scenario|


For expensive cards, check the collection first (`python3 ./scripts/collection.py --lookup "<name>"`). If there's a free copy, it's fair game as a powerful include. If not, try to recommend a cheaper alternative.

## Deck Categories

### On Theme Cards

These are cards that fit the overall theme of the commander deck.
Can be creatures, enchantments, artifacts that fit the overall goal of the deck.

#### Mana Values for Cards

Use this reference when choosing to keep or cut on-theme cards.


| Mana Value | Requirement |
| --- | --- |
| >=6 | Must dramatically change the game or provide an insurmountable advantage within one turn |
| 5 | Must provide a dramatic advantage the turn it comes down or will run away in game within 2 turns if not countered. |
| 4 | Must be powerful pieces that push your deck into overdrive or set you up to have an incredibly impactful next few turns |
| 1-3 | Need to be useful engine pieces that provide value turn after turn as the game progresses |


### Card Advantage

- Cards that get the user more cards.

- Needs to be a net positive and should not give positive outcomes to opponents

- Minimum x12 cards

- Should have synergy with the rest of the deck. Be on theme.

### Ramp

- Minimum x10 pieces of normal ramp

- Find x2 pieces of "explosive" ramp. These are cards that be gather up a ton of mana in a short burst for some cost.

### Lands

- Minimum x38 pieces of Land

- Ratio of Basic to Non-Basic Lands depends on the commander.

If the commander has more color variety (greater than 2 colors not counting colorless) then we might want more non-basic.

For a 2 color commander I like to go 13 basic + 13 basic + 13 non-basic

### Interaction

- These are cards that fit:
    - Removal: removes opponent's cards
    - Interruption: stops an opponent's move/task
    - Protection: protects my creatures from opponents.
    - Wrath: wipes the board

- Have x10 pieces of interaction (non wrath)

- Have x2 pieces of wrath

## Making Suggestions/Cuts

When finding replaces for cards that are in-effective always provide a table of cards that are being cut and for what reason. Display the replacement cards next to the cut card and include a reason for why we need the new card.

Use the `deck-swaps` skill for this: it covers finding candidates against `goal.md` and the table format (type, rarity, color spelled out, reason). To score or compare decks, use the `deck-score` skill. To see a deck with card images and charts, or review swaps by clicking accept or reject, use the `deck-view` skill.

## Config Bootstrap Script

If you only have a Scryfall CSV export, generate a starter config JSON:

```bash
mkdir -p tmp
python3 ./scripts/build_config_from_csv.py tmp/<deckname>.csv ./<deckname>_config.json
```
