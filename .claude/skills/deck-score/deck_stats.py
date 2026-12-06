"""Structure and curve stats for every active deck (or the ones named), used by the deck-score skill.

Usage: python3 .claude/skills/deck-score/deck_stats.py [deck-name ...]
Category counts come from rules-text patterns, so edicts, bounce and protection can be undercounted.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts")
from collection import card_key, load_collection  # noqa: E402
from find_buildable_commanders import categories  # noqa: E402

INDEX_PATH = Path("data/scryfall/default-cards-index.json")
MINIMUMS = {"lands": 38, "ramp": 10, "draw": 12, "interaction": 10, "wrath": 2}


def load_index() -> dict[str, dict]:
    index: dict[str, dict] = {}
    for name, card in json.loads(INDEX_PATH.read_text(encoding="utf-8")).items():
        key = card_key(name)
        # Reversible-card printings ("X // X") have no type line; keep the normal printing when both exist.
        if key not in index or not index[key].get("type_line"):
            index[key] = card
    return index


def deck_stats(cards: dict[str, int], index: dict[str, dict]) -> dict:
    stats = {"total": sum(cards.values()), "lands": 0, "ramp": 0, "draw": 0, "interaction": 0, "wrath": 0,
             "six_plus": 0, "value": 0.0, "unknown": []}
    costs: list[float] = []
    for key, qty in cards.items():
        card = index.get(key)
        if not card:
            stats["unknown"].append(key)
            continue
        stats["value"] += float(card.get("price_usd") or 0) * qty
        cats = categories(card)
        if "land" in cats:
            stats["lands"] += qty
            continue
        cmc = float(card.get("cmc") or 0)
        costs += [cmc] * qty
        stats["six_plus"] += qty if cmc >= 6 else 0
        for cat in ("ramp", "draw", "interaction", "wrath"):
            stats[cat] += qty if cat in cats else 0
    stats["avg_mv"] = sum(costs) / len(costs) if costs else 0.0
    return stats


def main() -> None:
    col = load_collection()
    index = load_index()
    names = sys.argv[1:] or sorted(col.decks)
    print("| Deck | Cards | Lands | Ramp | Draw | Interaction | Wrath | Avg MV | 6+ | Value | Below minimum |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for name in names:
        s = deck_stats(col.decks[name], index)
        short = [f"{k} {s[k]}/{m}" for k, m in MINIMUMS.items() if s[k] < m]
        if s["total"] != 100:
            short.insert(0, f"{s['total']} cards")
        print(f"| {name} | {s['total']} | {s['lands']} | {s['ramp']} | {s['draw']} | {s['interaction']} | {s['wrath']} "
              f"| {s['avg_mv']:.2f} | {s['six_plus']} | ${s['value']:.0f} | {', '.join(short) or 'none'} |")
        if s["unknown"]:
            print(f"|  ↳ not in bulk index: {', '.join(s['unknown'])} | | | | | | | | | | |")


if __name__ == "__main__":
    main()
