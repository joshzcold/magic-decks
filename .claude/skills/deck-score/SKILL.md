---
name: deck-score
description: Score the user's active commander decks out of 10 against their own goal.md and the deck rules in AGENTS.md (structure, curve, focus), with each deck's strongest point and biggest problem. Use when the user asks to score, rate, grade, rank or compare their decks, or asks how good or how healthy a deck is.
---

# Deck Score

Scores how well each deck in `decks/<name>/` does what its `goal.md` says. It is **not** a power level or bracket. Say so when presenting.

## 1. Gather the numbers

```bash
python3 .claude/skills/deck-score/deck_stats.py            # every active deck
python3 .claude/skills/deck-score/deck_stats.py katara-water-tribe
```

This prints cards, lands, ramp, draw, interaction, wrath, average mana value, the number of 6+ drops, value, and any category below the `AGENTS.md` minimums (lands 38, ramp 10, card advantage 12, interaction 10, wrath 2).

The categories come from rules-text patterns, so edicts ("each player sacrifices"), -X/-X wipes, bounce and protection are often undercounted. Before calling a deck short on interaction or wraths, check it by hand with `python3 .claude/skills/deck-swaps/card_facts.py --deck <name>`, and give the corrected number ("about 8 once edicts are counted").

Cards missing from the bulk index (e.g. some Secret Lair cards) are listed separately. Check them on Scryfall before calling them a problem.

## 2. Score each deck

Read `decks/<name>/goal.md` and the list, then score out of 10 in half points:

| Part | Weight | What it measures |
|---|---|---|
| **Structure** | ~4 | Exactly 100 cards, and each category minimum met. Not 100 cards is a hard problem: the deck isn't legal. Each category under its minimum costs points, more the further below it is |
| **Curve** | ~2 | Average mana value suits the plan: about 3 for most decks, higher only for big-mana plans. Count of 6+ drops against the `AGENTS.md` bar ("must dramatically change the game") |
| **Focus** | ~4 | How many cards serve the goal. Number of off-plan or weak slots (the cuts `deck-swaps` would find), cards that help opponents, a clear win route, and cards in the list that aren't owned |

Reference points: 8.5 or more is complete and focused with only minor gaps. 7 to 7.5 is a solid plan with one real hole. 6 to 6.5 is illegal as is, has several holes, or has many unowned cards.

## 3. Present

One table sorted by score, highest first:

```markdown
| Deck | Score | Strongest point | Biggest problem |
|---|---|---|---|
| **Eluge** | **8.5** | Most complete deck: 23 draw cards, 13 interaction, extra turns that close games | Only 1 board wipe |
```

- Use the deck's short name (commander or nickname), not the folder name.
- Bold anything that makes a deck illegal or unbuildable (wrong card count, unowned cards).
- When re-scoring, mark changed scores with ⬆️ or ⬇️ and say what changed.
- After the table, list quick fixes (legality, unowned cards, decks under 38 lands) and offer `deck-swaps` for the decks that would gain the most.
- Spell out any colors in words with emoji, as in `deck-swaps`.
