#!/usr/bin/env python3
"""Validate a deck config and write buy, pull and deck lists to builds/<deck>/.

Usage:
    python3 ./scripts/deck.py <name>_config.json [--deck NAME] [--no-live-prices]

Outputs:
    deck.txt  final 100 cards, "<qty> <name>", for import into Mythic Tools
    buy.txt   cards with no free copy in the collection, with prices and a total
    pull.txt  owned cards to take from the collection (and, for an active deck, cards to put back)
    deck.csv  full review table: status, category, cut reason, price, rules text
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from collection import BASICS, card_key, deck_name_for, load_collection, set_collection_path
from validate_deck_config import active_cards, report, validate

INDEX_PATH = Path("data/scryfall/default-cards-index.json")
BUILDS_DIR = Path("builds")
CATEGORY_LABELS = [
    ("lands", "Lands"),
    ("wrath", "Wrath"),
    ("interaction", "Interaction"),
    ("card_advantage", "Card Advantage"),
    ("ramp", "Ramp"),
]


def category_for(name: str, config: dict) -> str:
    for key, label in CATEGORY_LABELS:
        if name in config.get(key, []):
            return label
    return "On Theme"


def fetch_live_prices(names: list[str]) -> dict[str, str]:
    """Current USD prices from Scryfall's collection endpoint, 75 cards per request."""
    prices: dict[str, str] = {}
    for start in range(0, len(names), 75):
        batch = names[start:start + 75]
        body = json.dumps({"identifiers": [{"name": n.split(" // ")[0]} for n in batch]}).encode()
        request = urllib.request.Request(
            "https://api.scryfall.com/cards/collection",
            data=body,
            headers={"User-Agent": "MagicDeckBuilder/1.0", "Accept": "application/json", "Content-Type": "application/json"},
        )
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    found = json.loads(response.read()).get("data", [])
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    print(f"  live price lookup failed ({exc}); using bulk index prices", file=sys.stderr)
                    return prices
                time.sleep(2 * (attempt + 1))
        by_front = {card_key(c["name"]): c.get("prices", {}).get("usd") for c in found}
        for name in batch:
            if by_front.get(card_key(name)):
                prices[name] = by_front[card_key(name)]
        time.sleep(0.1)
    return prices


def money(value: str | None) -> str:
    return f"${float(value):.2f}" if value else "n/a"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("config", help="Deck config JSON")
    parser.add_argument("--deck", help="Deck name; matches decks/<name>/deck.txt when rebuilding an active deck")
    parser.add_argument("--no-live-prices", action="store_true", help="Use bulk index prices for buy cards")
    parser.add_argument("--collection", help="Collection CSV to read instead of collection/collection.csv")
    args = parser.parse_args()
    set_collection_path(args.collection)

    config_path = Path(args.config)
    config = json.loads(config_path.read_text(encoding="utf-8"))
    deck = args.deck or deck_name_for(config_path)

    print(f"Validating {config_path}")
    if not report(*validate(config)):
        sys.exit(1)

    index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    cards = active_cards(config)
    missing = [name for name in cards if name not in index]
    if missing:
        sys.exit(f"Cards not found in bulk index (check spelling or refresh bulk data): {missing}")

    col = load_collection()
    current = col.decks.get(deck)
    buy: dict[str, int] = {}
    pull: dict[str, int] = {}
    for name, count in cards.items():
        key = card_key(name)
        already_in_deck = min(current.get(key, 0), count) if current else 0
        needed = count - already_in_deck
        free = col.free_count(name, exclude_deck=deck) - already_in_deck
        if needed <= 0:
            continue
        take = min(max(free, 0), needed)
        if take:
            pull[name] = take
        if needed - take:
            buy[name] = needed - take

    put_back: dict[str, int] = {}
    if current:
        new_keys = {card_key(n): c for n, c in cards.items()}
        for key, count in current.items():
            extra = count - new_keys.get(key, 0)
            if extra > 0:
                put_back[col.names.get(key, key)] = extra

    prices = {name: index[name].get("price_usd") for name in cards}
    if buy and not args.no_live_prices:
        print(f"Fetching live prices for {len(buy)} card(s) to buy...")
        prices.update(fetch_live_prices(sorted(buy)))

    out = BUILDS_DIR / deck
    out.mkdir(parents=True, exist_ok=True)

    (out / "deck.txt").write_text("".join(f"{c} {n}\n" for n, c in sorted(cards.items())), encoding="utf-8")

    total = sum(float(prices.get(n) or 0) * c for n, c in buy.items())
    buy_lines = [f"{c} {n}  # {money(prices.get(n))}" for n, c in sorted(buy.items(), key=lambda kv: -float(prices.get(kv[0]) or 0))]
    (out / "buy.txt").write_text(
        "\n".join(buy_lines + [f"# Total: ${total:.2f} for {sum(buy.values())} card(s)"]) + "\n", encoding="utf-8"
    )

    pull_lines = []
    for name, count in sorted(pull.items()):
        if card_key(name) in BASICS:
            pull_lines.append(f"{count} {name}")
            continue
        printings = col.printings.get(card_key(name), [])
        more = f"; +{len(printings) - 3} more" if len(printings) > 3 else ""
        pull_lines.append(f"{count} {name}  # {'; '.join(printings[:3])}{more}")
    if put_back:
        pull_lines += ["", f"# Remove from decks/{deck}/deck.txt and return to the collection:"]
        pull_lines += [f"{c} {n}" for n, c in sorted(put_back.items())]
    (out / "pull.txt").write_text("\n".join(pull_lines) + "\n", encoding="utf-8")

    cut_reasons = config.get("cut_reasons", {})
    with (out / "deck.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Quantity", "Card", "Status", "Category", "Cut Reason", "Mana Value", "Price", "Set", "Rarity", "Type", "Rule Text"])
        for entry in sorted(config["decklist"], key=lambda e: e["name"]):
            name = entry["name"]
            card = index.get(name, {})
            if name in cut_reasons:
                status = "cut"
            elif name in buy:
                status = "buy" if name not in pull else "partial"
            elif current and current.get(card_key(name), 0) >= cards[name]:
                status = "in deck"
            else:
                status = "owned"
            cmc = card.get("cmc", "")
            writer.writerow([
                entry.get("count", 1), name, status, category_for(name, config), cut_reasons.get(name, ""),
                int(cmc) if isinstance(cmc, float) and cmc.is_integer() else cmc,
                money(prices.get(name) or card.get("price_usd")), (card.get("set") or "").upper(),
                (card.get("rarity") or "").title(), card.get("type_line", ""),
                (card.get("oracle_text") or "").replace("\n", " "),
            ])

    print(f"\n{deck}: {sum(cards.values())} cards -> {out}/")
    if current:
        print(f"  rebuilding active deck decks/{deck}/deck.txt: {sum(put_back.values())} card(s) to put back")
    print(f"  pull from collection: {sum(pull.values())} card(s)  (pull.txt)")
    print(f"  buy: {sum(buy.values())} card(s), ${total:.2f}  (buy.txt)")
    for line in buy_lines:
        print(f"    {line}")
    print("\nOnce assembled, import deck.txt into Mythic Tools and save the list as "
          f"decks/{deck}/deck.txt so its cards count as taken.")


if __name__ == "__main__":
    main()
