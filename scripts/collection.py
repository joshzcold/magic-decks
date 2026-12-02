#!/usr/bin/env python3
"""Collection and active-deck accounting.

The collection is a Mythic Tools CSV export at collection/collection.csv. Active decks are
decks/*.txt; every card in them is treated as pulled from the collection, so a card is only
free for a new deck when owned copies exceed copies used across active decks.
"""
from __future__ import annotations

import argparse
import csv
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

COLLECTION_PATH = Path("collection/collection.csv")
DECKS_DIR = Path("decks")
BASICS = {"plains", "island", "swamp", "mountain", "forest", "wastes"}

# "1 Card Name", "1x Card Name", "1 Card Name (SET) 123", "1 Card Name (SET) 123 *F*"
DECK_LINE = re.compile(r"^(\d+)x?\s+(.+?)(?:\s+\([A-Za-z0-9]+\)(?:\s+\S+)?)?(?:\s+\*[A-Z]+\*)*\s*$")
TOKEN_SET = re.compile(r"^t[a-z0-9]{3}$", re.IGNORECASE)
SECTION_HEADERS = {"deck", "commander", "sideboard", "maybeboard", "companion", "about"}


def card_key(name: str) -> str:
    """Normalize a card name for matching: front face, casefolded, accents stripped."""
    front = name.split(" // ")[0].strip()
    return unicodedata.normalize("NFKD", front.casefold()).encode("ascii", "ignore").decode()


def parse_deck_line(line: str) -> tuple[int, str] | None:
    line = line.strip()
    if not line or line.startswith(("#", "//")) or line.casefold().rstrip(":") in SECTION_HEADERS:
        return None
    match = DECK_LINE.match(line)
    if not match:
        return None
    return int(match.group(1)), match.group(2).strip()


def load_deck(path: Path, names: dict[str, str] | None = None) -> Counter:
    cards: Counter = Counter()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        parsed = parse_deck_line(line)
        if parsed:
            cards[card_key(parsed[1])] += parsed[0]
            if names is not None:
                names.setdefault(card_key(parsed[1]), parsed[1])
    return cards


@dataclass
class Collection:
    owned: Counter = field(default_factory=Counter)
    names: dict[str, str] = field(default_factory=dict)
    decks: dict[str, Counter] = field(default_factory=dict)
    tokens: set[str] = field(default_factory=set)
    printings: dict[str, list[str]] = field(default_factory=dict)

    def used(self, exclude_deck: str | None = None) -> Counter:
        total: Counter = Counter()
        for deck, cards in self.decks.items():
            if deck != exclude_deck:
                total.update(cards)
        return total

    def free(self, exclude_deck: str | None = None) -> Counter:
        """Copies not committed to an active deck. Pass exclude_deck when evaluating that deck itself."""
        used = self.used(exclude_deck)
        return Counter({k: q - used.get(k, 0) for k, q in self.owned.items() if q - used.get(k, 0) > 0})

    def free_count(self, name: str, exclude_deck: str | None = None) -> int:
        key = card_key(name)
        used = sum(cards.get(key, 0) for deck, cards in self.decks.items() if deck != exclude_deck)
        return max(self.owned.get(key, 0) - used, 0)

    def overcommitted(self) -> dict[str, tuple[int, dict[str, int]]]:
        """Cards whose active-deck usage exceeds owned copies (basics excluded)."""
        result = {}
        for key, used in self.used().items():
            if key in BASICS or used <= self.owned.get(key, 0):
                continue
            result[key] = (self.owned.get(key, 0), {d: c[key] for d, c in self.decks.items() if key in c})
        return result


def load_collection(collection_path: Path = COLLECTION_PATH, decks_dir: Path = DECKS_DIR) -> Collection:
    if not collection_path.exists():
        raise SystemExit(
            f"Collection not found at {collection_path}. Export it from Mythic Tools as CSV and save it there."
        )
    col = Collection()
    with collection_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("English Name") or row.get("Card Name") or "").strip()
            if not name:
                continue
            key = card_key(name)
            col.owned[key] += int(row.get("Quantity") or 1)
            col.names.setdefault(key, name)
            finish = "" if (row.get("Finish") or "nonfoil") == "nonfoil" else f" {row['Finish']}"
            where = f" in {row['Container Name']}" if row.get("Container Name") else ""
            col.printings.setdefault(key, []).append(
                f"{(row.get('Set Code') or '?').upper()} #{row.get('Collector Number') or '?'}{finish}{where}"
            )
            if TOKEN_SET.match(row.get("Set Code") or "") or name.endswith(" Emblem"):
                col.tokens.add(key)
    for path in sorted(decks_dir.glob("*.txt")):
        col.decks[path.stem] = load_deck(path, col.names)
    return col


def deck_name_for(path: str | Path) -> str:
    """Map a config, csv or txt path to its decks/<name>.txt stem."""
    stem = Path(path).stem
    return stem[: -len("_config")] if stem.endswith("_config") else stem


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lookup", metavar="NAME", action="append", help="Show owned, in-deck and free copies")
    parser.add_argument("--summary", action="store_true", help="Show collection and active deck totals")
    args = parser.parse_args()

    col = load_collection()
    if args.lookup:
        for name in args.lookup:
            key = card_key(name)
            owned = col.owned.get(key, 0)
            in_decks = {d: c[key] for d, c in col.decks.items() if key in c}
            label = col.names.get(key, name)
            usage = ", ".join(f"{d} x{n}" for d, n in in_decks.items()) or "none"
            print(f"{label}: owned {owned}, in decks [{usage}], free {col.free_count(name)}")
        return

    print(f"Collection: {sum(col.owned.values())} cards, {len(col.owned)} unique ({COLLECTION_PATH})")
    print(f"Free for new decks: {sum(col.free().values())} cards, {len(col.free())} unique")
    for deck, cards in col.decks.items():
        missing = [k for k, n in cards.items() if k not in BASICS and col.owned.get(k, 0) < n]
        print(f"  decks/{deck}.txt: {sum(cards.values())} cards, {len(missing)} not in collection")
    over = col.overcommitted()
    if over:
        print("\nOver-committed (used in active decks more times than owned):")
        for key, (owned, decks) in sorted(over.items()):
            print(f"  {col.names.get(key, key)}: owned {owned}, used {decks}")


if __name__ == "__main__":
    main()
