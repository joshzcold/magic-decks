"""Apply a deck's finished swaps (accepted, Pulled and Found) to decks/<deck>/deck.txt.

Usage: python3 .claude/skills/deck-view/apply_swaps.py <deck> [--dry-run]
Each applied swap is marked "applied" in builds/<deck>/swaps.json so the page stops counting it as a change.
Cuts come off non-foil lines first; adds are appended as "1 <name>".
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, "scripts")
from collection import card_key, load_deck, parse_deck_line  # noqa: E402


def finished(swap: dict, decision: dict) -> bool:
    return (decision.get("status") == "accepted" and not swap.get("applied")
            and (not swap.get("cut") or decision.get("pulled")) and (not swap.get("add") or decision.get("found")))


def remove_one(lines: list[str], name: str) -> list[str]:
    matches = [i for i, line in enumerate(lines) if (p := parse_deck_line(line)) and card_key(p[1]) == card_key(name)]
    if not matches:
        raise SystemExit(f"{name} is not in the deck list")
    i = sorted(matches, key=lambda i: "*F*" in lines[i])[0]
    qty = parse_deck_line(lines[i])[0]
    if qty == 1:
        return lines[:i] + lines[i + 1:]
    rest = lines[i].lstrip()[len(str(qty)):]
    return lines[:i] + [f"{qty - 1}{rest}"] + lines[i + 1:]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("deck")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    deck_path = Path("decks") / args.deck / "deck.txt"
    swaps_path = Path("builds") / args.deck / "swaps.json"
    decisions_path = Path("builds") / args.deck / "decisions.json"
    proposal = json.loads(swaps_path.read_text(encoding="utf-8"))
    decisions = json.loads(decisions_path.read_text(encoding="utf-8")).get("swaps", {}) if decisions_path.exists() else {}

    lines = deck_path.read_text(encoding="utf-8").splitlines()
    before = sum(load_deck(deck_path).values())
    applied = []
    for i, swap in enumerate(proposal["swaps"]):
        sid = swap.get("id") or str(i + 1)
        decision = decisions.get(sid, {})
        options = swap.get("options") or []
        # A swap with options adds the one chosen on the page; once applied it keeps only that card.
        chosen = options[min(decision.get("choice") or 0, len(options) - 1)] if options else None
        if not finished({**swap, "add": chosen["add"]} if chosen else swap, decision):
            continue
        if chosen:
            swap.pop("options")
            swap["add"] = chosen["add"]
            swap["reason"] = chosen.get("reason", swap.get("reason", ""))
        if swap.get("cut"):
            lines = remove_one(lines, swap["cut"])
        if swap.get("add"):
            lines.append(f"1 {swap['add']}")
        swap["id"], swap["applied"] = sid, True
        applied.append(f"{swap.get('cut') or '(empty slot)'} -> {swap.get('add') or '(nothing)'}")

    if not applied:
        print("No finished swaps to apply (each needs Accept plus Pulled and Found).")
        return
    print("\n".join(applied))
    if args.dry_run:
        return
    deck_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    swaps_path.write_text(json.dumps(proposal, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{deck_path}: {before} -> {sum(load_deck(deck_path).values())} cards")


if __name__ == "__main__":
    main()
