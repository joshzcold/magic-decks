#!/usr/bin/env python3
"""Validate a deck config JSON.

Usage:
    python3 ./scripts/validate_deck_config.py <config.json>

Checks:
    1. Active card count == 100
    2. Category minimums met (lands 38, ramp 10, card_advantage 12, interaction 10, wrath 2)
    3. No duplicate entries in category lists
    4. All cut_reasons cards exist in decklist
    5. All category list cards exist in decklist (and are not cut)

Ownership is not part of the config: scripts/deck.py works out what to buy and pull from the collection.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

CATEGORY_MINIMUMS = {
    "ramp": 10,
    "card_advantage": 12,
    "interaction": 10,
    "wrath": 2,
}
LAND_MINIMUM = 38
CATEGORIES = ["lands", "ramp", "card_advantage", "interaction", "wrath"]


def active_cards(config: dict) -> dict[str, int]:
    cuts = set(config.get("cut_reasons", {}))
    cards: dict[str, int] = {}
    for entry in config.get("decklist", []):
        if entry["name"] not in cuts:
            cards[entry["name"]] = cards.get(entry["name"], 0) + int(entry.get("count", 1))
    return cards


def validate(config: dict) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a deck config."""
    errors: list[str] = []
    warnings: list[str] = []
    all_names = {e["name"] for e in config.get("decklist", [])}
    cuts = set(config.get("cut_reasons", {}))
    active = active_cards(config)

    total = sum(active.values())
    if total != 100:
        errors.append(f"Active card count is {total}, expected 100")

    for name in cuts - all_names:
        errors.append(f"cut_reasons references '{name}' which is not in decklist")

    for cat in CATEGORIES:
        dupes = [name for name, count in Counter(config.get(cat, [])).items() if count > 1]
        if dupes:
            errors.append(f"Duplicate entries in '{cat}': {dupes}")
        for name in config.get(cat, []):
            if name not in all_names:
                errors.append(f"'{cat}' references '{name}' which is not in decklist")
            elif name in cuts:
                warnings.append(f"'{cat}' references '{name}' which is marked as cut; remove it from the category list")

    for cat, minimum in CATEGORY_MINIMUMS.items():
        count = sum(1 for name in config.get(cat, []) if name in active)
        if count < minimum:
            errors.append(f"'{cat}' has {count} active cards, minimum is {minimum}")

    lands = set(config.get("lands", []))
    land_total = sum(count for name, count in active.items() if name in lands)
    if land_total < LAND_MINIMUM:
        errors.append(f"Land count is {land_total}, minimum is {LAND_MINIMUM}")

    for legacy in ("have_physical", "adds"):
        if legacy in config:
            warnings.append(f"'{legacy}' is ignored; ownership and changes are computed from collection/ and decks/")
    return errors, warnings


def report(errors: list[str], warnings: list[str]) -> bool:
    for w in warnings:
        print(f"  ⚠  {w}")
    for e in errors:
        print(f"  ✗  {e}")
    status = "FAILED" if errors else "PASSED"
    print(f"Validation {status}: {len(errors)} error(s), {len(warnings)} warning(s)")
    return not errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a deck config JSON.")
    parser.add_argument("config", help="Path to deck config JSON")
    args = parser.parse_args()

    config_path = Path(args.config)
    if not config_path.exists():
        sys.exit(f"Config file not found: {config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    print(f"Config: {config_path} ({sum(active_cards(config).values())} active cards, {len(config.get('cut_reasons', {}))} cut)")
    if not report(*validate(config)):
        sys.exit(1)


if __name__ == "__main__":
    main()
