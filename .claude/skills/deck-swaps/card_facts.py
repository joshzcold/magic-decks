"""Print the table facts for swap cards: type, rarity of the owned printing, colors in words, price and free copies.

Usage: python3 .claude/skills/deck-swaps/card_facts.py [--collection PATH] "Card A" "Card B" ...
       python3 .claude/skills/deck-swaps/card_facts.py --deck <name>   # whole list with rules text
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, "scripts")
from collection import card_key, load_collection, load_deck, set_collection_path  # noqa: E402

INDEX_PATH = Path("data/scryfall/default-cards-index.json")
COLOR_WORDS = {"W": "⚪ White", "U": "🔵 Blue", "B": "⚫ Black", "R": "🔴 Red", "G": "🟢 Green"}
RARITY_ORDER = ["common", "uncommon", "rare", "mythic", "special", "bonus"]


def card_type(type_line: str) -> str:
    front = type_line.split(" // ")[0]
    main, _, sub = front.partition(" — ")
    for word in ("Equipment", "Aura", "Dragon"):
        if word in sub.split():
            return f"{main} ({word})"
    return main


def colors(identity: list[str]) -> str:
    return " ".join(COLOR_WORDS[c] for c in "WUBRG" if c in identity) or "◇ Colorless"


def owned_rarities(path: Path) -> dict[str, set[str]]:
    rarities: dict[str, set[str]] = defaultdict(set)
    if path.exists():
        with path.open(encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                if row.get("Rarity"):
                    rarities[card_key(row["Card Name"])].add(row["Rarity"].lower())
    return rarities


def print_deck(name: str, index: dict[str, dict]) -> None:
    deck = load_deck(Path("decks") / name / "deck.txt")
    rows = sorted(deck.items(), key=lambda item: float(index.get(item[0], {}).get("cmc") or 0))
    lands = 0
    for key, qty in rows:
        card = index.get(key, {})
        if "Land" in card.get("type_line", "") and "Creature" not in card.get("type_line", ""):
            lands += qty
            continue
        text = card.get("oracle_text", "?").replace("\n", " / ")
        print(f"{qty} {card.get('name', key)} {card.get('mana_cost', '')} | {card_type(card.get('type_line', ''))} | {text}")
    print(f"Lands: {lands}; total cards: {sum(deck.values())}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cards", nargs="*")
    parser.add_argument("--deck", help="Print decks/<name>/deck.txt with mana cost, type and rules text")
    parser.add_argument("--collection", help="Collection CSV, e.g. tmp/collection_clean.csv")
    args = parser.parse_args()

    set_collection_path(args.collection)
    col = load_collection()
    index: dict[str, dict] = {}
    for name, card in json.loads(INDEX_PATH.read_text(encoding="utf-8")).items():
        key = card_key(name)
        # Reversible-card printings ("X // X") have no type line; keep the normal printing when both exist.
        if key not in index or not index[key].get("type_line"):
            index[key] = card
    if args.deck:
        print_deck(args.deck, index)
        return
    rarities = owned_rarities(col.path)
    free = col.free()

    print("| Card | Type | Rarity | Color | Price | Free |")
    print("|---|---|---|---|---|---|")
    for name in args.cards:
        key = card_key(name)
        card = index.get(key)
        if not card:
            print(f"| {name} | ? | ? | ? | ? | {free.get(key, 0)} |")
            continue
        owned = rarities.get(key) or {card.get("rarity", "")}
        rarity = "/".join(r.capitalize() for r in sorted(owned, key=lambda r: RARITY_ORDER.index(r) if r in RARITY_ORDER else 99))
        price = f"${card['price_usd']}" if card.get("price_usd") else "?"
        color = colors(card.get("color_identity", []))
        print(f"| {card['name']} | {card_type(card.get('type_line', ''))} | {rarity} | {color} | {price} | {free.get(key, 0)} |")


if __name__ == "__main__":
    main()
