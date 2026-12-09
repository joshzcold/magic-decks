---
name: deck-swaps
description: Suggest cut and add swaps for an active commander deck using free cards from the collection, justified against the deck's goal.md, and present them in the standard swap table (type, rarity, color in words, reason). Use when the user asks for upgrades, swaps, cuts, improvements, or what to change in one or more of their decks.
---

# Deck Swaps

Suggest upgrades for decks in `decks/<name>/`. Every swap must be justified by the deck's `goal.md`, not by EDHREC numbers.

## 1. Read the goal and the list

- Read `decks/<name>/goal.md`. If it's missing, draft one from the list and confirm it with the user before suggesting swaps.
- Respect anything under **Avoid**, and leave cards named in open **Confirm** questions alone until the user answers.
- Dump the list with rules text so cuts are judged on what the cards actually do:

```bash
python3 .claude/skills/deck-swaps/card_facts.py --deck <name>
python3 ./scripts/collection.py   # also warns about double-entered decks
```

If `collection.py` warns about double-entered decks, write `tmp/collection_clean.csv` with `--write-clean` and pass `--collection tmp/collection_clean.csv` everywhere below.

## 2. Find candidates

- Search the free pool by what the goal needs (oracle text patterns, colors inside the commander's identity), not only by EDHREC lists. EDHREC (`find_buildable_commanders.py --commander`) is a source of ideas, never the reason.
- Only suggest cards with a free copy (owned copies exceed copies used in all `decks/*/deck.txt`).
- Prefer free copies from regular sets. When every free copy is from a Commander precon set, mention it: precons not in `decks/` and double-entered precons make those copies look free when they aren't.
- When several decks want the same single free copy, give it to the deck that uses it best and don't suggest it twice.
- Check commander interactions by hand. Example: Ophiomancer does nothing next to The Serpent Society, which is itself a Snake.

## 3. Choose cuts

A cut needs a concrete flaw:
- fails the mana value bar in `AGENTS.md` (6+ must dramatically change the game, 5 must swing the game quickly, and so on)
- off the goal's plan, or listed under Avoid
- helps opponents (gives them cards or permanents)
- card draw that leaves hand size the same, when real draw is available
- strictly worse than an available free card

Keep category counts in mind (lands 38, ramp 10, card advantage 12, interaction 10, wrath 2). Prefer like-for-like swaps, and say when a swap moves a card between categories.

## 4. Present the table

Get the facts for every cut and add in one call:

```bash
python3 .claude/skills/deck-swaps/card_facts.py --collection tmp/collection_clean.csv "Card A" "Card B" ...
```

It prints type, rarity of the owned printing (both if more than one is owned, e.g. Common/Rare), color identity in words, price and free copies. Use its values; don't guess rarity or color.

One table per deck, headed by the deck's short name and goal:

```markdown
### Gisa (Zombie sacrifice)
| Cut | Type | Rarity | Color | Add | Type | Rarity | Color | Reason |
|---|---|---|---|---|---|---|---|---|
| Marchesa's Decree | Enchantment | Uncommon | ⚫ Black | Liliana, Dreadhorde General ($12) | Legendary Planeswalker | Mythic | ⚫ Black | Defensive card out. Liliana draws when your creatures die and makes Zombies |
| Swamp | Basic Land | Common | ⚫ Black | Phyrexian Tower ($32) | Legendary Land | Mythic | ⚫ Black | A sacrifice outlet that also makes two black mana |
```

Formatting rules:
- **Colors are an emoji plus the word:** ⚪ White, 🔵 Blue, ⚫ Black, 🔴 Red, 🟢 Green, ◇ Colorless. Multicolor lists each one separated by a space (⚪ White 🔵 Blue). Never W/U/B/R/G letters.
- **Rarity is a word:** Common, Uncommon, Rare, Mythic. Unowned cards use Scryfall's rarity.
- **Type** is the front-face type line without subtypes, adding (Equipment), (Aura) or (Dragon) when it matters. Basic lands are "Basic Land".
- Put the price after the card name when it's over $1.
- **Reason** says what the cut does wrong and what the add does with this commander and named cards in the deck. Keep it to one or two short sentences.
- Empty slots (a list under 100) use `*(empty slot)*` in the Cut column. A forced cut with no add (a list over 100) uses `*(nothing)*` in the Add column.
- For an unbuilt or partly owned deck, use an "Unowned | ... | Free stand-in" table instead.

After the tables, briefly note anything that changes a deck's shape (spells becoming creatures, color balance shifting), and list open goal questions that held back swaps.

Then write the same swaps to `builds/<name>/swaps.json` and open the visual review with the `deck-view` skill, so the user can see the cards and accept or reject each swap in the browser.

## 5. Apply only when asked

Read `builds/<name>/decisions.json` once the user has saved their choices, and rework rejected swaps that carry a note. Don't edit `decks/<name>/deck.txt` until the user has physically made the swaps. To prepare a build, write a config and run `python3 ./scripts/deck.py <name>_config.json` for the pull list.
