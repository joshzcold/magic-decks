---
name: deck-view
description: Build a visual HTML page for an active commander deck with card images, proposed swaps the user accepts or rejects in the browser, before/after charts (categories against minimums, mana curve, color sources) and a game-plan diagram from goal.md. Use when the user wants to see a deck, review swaps visually, or asks for card images, charts or diagrams of a deck. Also writes a checkbox pull list sorted the way the collection is stored, for when the user is pulling cards to build or update a deck. The deck-swaps skill hands off to it.
---

# Deck View

Turns a deck and its proposed swaps into `builds/<deck>/view.html`. The user decides in the browser (Accept, Reject or Comment), and every change saves automatically to `builds/<deck>/decisions.json`.

## 1. Write the proposal

Write `builds/<deck>/swaps.json` (drafts live in `builds/`, never in `decks/`). Use exact Scryfall names.

```json
{
  "title": "Yurlok of Scorch Thrash",
  "commander": "Yurlok of Scorch Thrash",
  "categories": {"Chain Reaction": ["wrath"], "Harbinger of the Hunt": []},
  "plan": [
    {"name": "Chaos", "note": "One line from goal.md", "cards": ["Xantcha, Sleeper Agent", "War's Toll"]}
  ],
  "swaps": [
    {"round": "Fill the holes", "cut": "Fog", "add": "Sol Ring", "reason": "Same reason text as the swap table"},
    {"round": "Optional", "optional": true, "cut": "Nightshade Harvester", "add": "Painful Quandary", "reason": "..."}
  ]
}
```

- **plan** (optional): the steps of "How It Wins" with the cards that serve each one. They become the plan diagram and the first groups of the deck grid. Leave it out and the steps come from the numbered "How It Wins" list in `goal.md`, with every card that step names (full name, or the part before the comma). Write it by hand only when the goal's lists are too thin. Cards not in a step are grouped by category.
- **swaps:** the `deck-swaps` table, one entry per row. The page groups them by the added card's type (Creatures, Artifacts, Lands…) or by `round`, with a toggle. Leave `cut` out for an empty slot and `add` out for a forced cut. `step` puts the add into that plan step (use the step's bold name from `goal.md`). Undecided swaps count as applied unless `optional` is true. A free card holding the slot until an unowned card is bought is `"temporary": true` with `cut` set to the card to buy: the stand-in shows in the deck and charts tagged STAND-IN, while the card it replaces stays on the buy list under "Waiting to buy".
- **options** (optional, instead of `add` and `reason`): `[{"add": "Card A", "reason": "..."}, {"add": "Card B", "reason": "..."}]` offers several adds for one cut. The page shows them as cards to pick from, and the chosen one drives the reason, charts and buy list. The choice saves as `choice` (0-based) in `decisions.json`, and `apply_swaps.py` writes the chosen card and drops the other options. Don't offer the same single free copy in two swaps.
- **combos** (optional): `[{"name": "Endless drain", "kind": "Infinite" | "Engine", "cards": ["Enduring Tenacity", "Exquisite Blood"], "how": "...", "result": "..."}]`. They show in a Combos section, checked against the deck after the swaps: pieces added by a swap are tagged NEW, and pieces not in the deck are tagged NOT IN DECK. Only list real interactions, and check the rules text of every piece.
- **title** and **commander** (optional): default to the `goal.md` heading and the cards tagged `[Commander]` in `deck.txt`.
- **categories:** hand corrections where the rules-text patterns are wrong (X-damage wipes, edicts, pingers counted as wraths). Check the Wraths and Interaction numbers against the list before writing this.

`swaps.json` is optional: without it the page shows the deck, charts and grid only.

## 2. Build and serve

```bash
python3 .claude/skills/deck-view/deck_view.py <deck> --collection tmp/collection_clean.csv --serve --open
```

Every active deck gets a tab (named from its `goal.md` title, with a blue dot while any swap is undecided, or a purple dot while a comment waits on a reply), and the deck named on the command line opens first. Without a deck name and without `--serve`, every deck's page is written. Always pass `--open` so the page opens in the user's default browser as soon as it's built. Run it in the background and also give the user `http://127.0.0.1:8765/<deck>/` in case the browser didn't open. If the port is taken because a server from earlier is still running, don't start another: open the URL with `xdg-open` (Linux) or `open` (macOS). The server rebuilds the page on every load, so edits to `swaps.json` show after a refresh. Without `--serve` it writes the file (and opens it with `--open`); choices then stay in the browser, and Download choices or Copy as JSON hands them over.

## 3. Read the choices back

Choices save as the user clicks, so read `builds/<deck>/decisions.json` whenever they say they've reviewed a deck:

- `swaps` maps each swap id (its 1-based position, or its `id` field) to `{"status": "accepted" | "rejected" | "comment" | "pending", "note": "...", "pulled": true | false, "found": true | false}`; `swap_list` repeats this with the card names.
- **comment** means the user is undecided: answer the note in the swap's `reply` field (shown on the page under the reason) and briefly in chat, and if it points to a better card, rework the swap. Until it's resolved, a commented swap counts as applied in the page's numbers, like an undecided one.
- Rejected swaps with a note are requests: find a different add or cut for that slot, update `swaps.json`, and ask the user to refresh.
- Give a reworked swap a new `id` (e.g. `2b`) so it shows as undecided; keep the ids of swaps you didn't change so their choices stick. Remove rejected swaps you aren't replacing.
- When the user's note shows the goal was wrong (a card they want kept is under Avoid), update `goal.md` too.
- Once everything is accepted or dropped, write `<deck>_config.json` from the accepted swaps and run `python3 ./scripts/deck.py <deck>_config.json` for the pull and buy lists. Don't edit `decks/<deck>/deck.txt` until the user has physically made the swaps: accepted swaps get a **Pulled** checkbox under the cut card (taken out of the deck) and a **Found** checkbox under the add (found in the collection). A swap is physically done when both are ticked (only the one that applies for an empty slot or a cut with no add). When the user says swaps are done, apply them with `python3 .claude/skills/deck-view/apply_swaps.py <deck>` (try `--dry-run` first). It writes only finished swaps (accepted, Pulled and Found) to `decks/<deck>/deck.txt`, taking cuts off non-foil lines first, and marks them `applied` in `swaps.json` so the page treats them as part of the current list. Then remind the user to update the deck in Mythic Tools.

Stop the server when the review is over.

## 4. Pull checklist

When the user is pulling cards from the collection, run `scripts/deck.py` first, then:

```bash
python3 .claude/skills/deck-view/pull_list.py <deck> --collection tmp/collection_clean.csv --open
```

It writes `builds/<deck>/pull.html`, which matches how the bulk is stored:

| Section | Grouped by | Tag on each card |
| --- | --- | --- |
| Stand-ins (`temporary` swaps in `swaps.json`) | type | which card it stands in for |
| Just bought (names in `builds/<deck>/bought.txt`) | type | |
| Bulk: non-basic lands, every rarity | type | |
| Bulk: commons | color | color and type |
| Bulk: legendary, uncommon and better | type | color |
| Bulk: uncommon and better | type | color |
| Other boxes, then other decks | type | container |
| Basic lands | | |

Within each group cards sort by color (White, Blue, Black, Red, Green, multicolor, colorless), then name. Rarity comes from the owned printing, since the same card can be common in one set and rare in another. Each row shows the printing's image (click to enlarge) and its set and number.

Ticks save in the browser per deck. `--tick "<card or section>"` ticks cards once on the next load, e.g. `--tick "Just bought"` after a purchase. When the user can't find a card, add it to `builds/<deck>/missing.txt` as `<name>  # <what replaced it>`: the page lists it in a red "Not found yet" box. Collection rows for cards from Commander precons are often wrong (precons that aren't in `decks/`, or double-entered), so prefer copies from regular sets when picking a replacement.
