---
name: deck-view
description: Build a visual HTML page for an active commander deck with card images, proposed swaps the user accepts or rejects in the browser, before/after charts (categories against minimums, mana curve, color sources) and a game-plan diagram from goal.md. Use when the user wants to see a deck, review swaps visually, or asks for card images, charts or diagrams of a deck. The deck-swaps skill hands off to it.
---

# Deck View

Turns a deck and its proposed swaps into `builds/<deck>/view.html`. The user decides in the browser, and the choices come back as `builds/<deck>/decisions.json`.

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
- **swaps:** the `deck-swaps` table, one entry per row. Leave `cut` out for an empty slot and `add` out for a forced cut. `step` puts the add into that plan step (use the step's bold name from `goal.md`). Undecided swaps count as applied unless `optional` is true; mark stand-ins for unowned cards optional.
- **title** and **commander** (optional): default to the `goal.md` heading and the commander cards it names.
- **categories:** hand corrections where the rules-text patterns are wrong (X-damage wipes, edicts, pingers counted as wraths). Check the Wraths and Interaction numbers against the list before writing this.

`swaps.json` is optional: without it the page shows the deck, charts and grid only.

## 2. Build and serve

```bash
python3 .claude/skills/deck-view/deck_view.py <deck> --collection tmp/collection_clean.csv --serve --open
```

Every active deck gets a tab (named from its `goal.md` title, with a dot when it has `swaps.json`), and the deck named on the command line opens first. Without a deck name and without `--serve`, every deck's page is written. Always pass `--open` so the page opens in the user's default browser as soon as it's built. Run it in the background and also give the user `http://127.0.0.1:8765/<deck>/` in case the browser didn't open. If the port is taken because a server from earlier is still running, don't start another: open the URL with `xdg-open` (Linux) or `open` (macOS). The server rebuilds the page on every load, so edits to `swaps.json` show after a refresh. Without `--serve` it writes the file (and opens it with `--open`); then Save downloads `decisions.json` instead, and Copy as JSON works everywhere.

## 3. Read the choices back

When the user says they're done, read `builds/<deck>/decisions.json`:

- `swaps` maps each swap id (its 1-based position, or its `id` field) to `{"status": "accepted" | "rejected" | "pending", "note": "..."}`; `swap_list` repeats this with the card names.
- Rejected swaps with a note are requests: find a different add or cut for that slot, update `swaps.json`, and ask the user to refresh.
- Once everything is accepted or dropped, write `<deck>_config.json` from the accepted swaps and run `python3 ./scripts/deck.py <deck>_config.json` for the pull and buy lists. Don't edit `decks/<deck>/deck.txt` until the user has physically made the swaps.

Stop the server when the review is over.
