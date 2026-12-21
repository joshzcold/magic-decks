#!/usr/bin/env python3
"""Collection and active-deck accounting.

The collection is a Mythic Tools CSV export at collection/collection.csv. Active decks are
decks/<name>/deck.txt; every card in them is treated as pulled from the collection, so a card is only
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
NOT_MINE_PATH = Path("collection/not_mine.txt")
DECKS_DIR = Path("decks")
BASICS = {"plains", "island", "swamp", "mountain", "forest", "wastes"}

# "1 Card Name", "1x Card Name", "1 Card Name (SET) 123", "1 Card Name (SET) 123 *F*"
# Trailing Archidekt tags are allowed: categories in [brackets] and a ^label^.
DECK_LINE = re.compile(
    r"^(\d+)x?\s+(.+?)(?:\s+\([A-Za-z0-9]+\)(?:\s+[^\s\[^]+)?)?(?:\s+\*[A-Z]+\*)*(?:\s+\[[^\]]*\])?(?:\s+\^[^^]*\^)?\s*$"
)
COMMANDER_TAG = re.compile(r"\[([^\]]*)\]")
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


def load_commanders(path: Path) -> list[str]:
    """Card names tagged [Commander] (Archidekt's category syntax) or listed under a Commander section header."""
    commanders, section = [], None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        header = line.strip().casefold().rstrip(":")
        if header in SECTION_HEADERS:
            section = header
            continue
        parsed = parse_deck_line(line)
        tag = COMMANDER_TAG.search(line)
        tagged = tag and "commander" in [c.split("{")[0].strip().casefold() for c in tag.group(1).split(",")]
        if parsed and (section == "commander" or tagged):
            commanders.append(parsed[1])
    return commanders


@dataclass
class Collection:
    owned: Counter = field(default_factory=Counter)
    names: dict[str, str] = field(default_factory=dict)
    decks: dict[str, Counter] = field(default_factory=dict)
    tokens: set[str] = field(default_factory=set)
    printings: dict[str, list[str]] = field(default_factory=dict)
    suspect: Counter = field(default_factory=Counter)
    reserved: dict[str, Counter] = field(default_factory=dict)
    path: Path = COLLECTION_PATH

    def used(self, exclude_deck: str | None = None, owner: str | None = None) -> Counter:
        """Copies in active decks, plus copies reserved for a deck that aren't in it yet. The owner's reservations are left out."""
        total: Counter = Counter()
        for deck, cards in self.decks.items():
            if deck != exclude_deck:
                total.update(cards)
        for deck, cards in self.reserved.items():
            if deck not in (exclude_deck, owner):
                in_deck = self.decks.get(deck, Counter())
                total.update({k: q - in_deck.get(k, 0) for k, q in cards.items() if q > in_deck.get(k, 0)})
        return total

    def free(self, exclude_deck: str | None = None, owner: str | None = None) -> Counter:
        """Copies not committed to an active deck. Pass exclude_deck when evaluating that deck itself, or owner to
        let one deck use the cards reserved for it."""
        used = self.used(exclude_deck, owner)
        return Counter({k: q - used.get(k, 0) for k, q in self.owned.items() if q - used.get(k, 0) > 0})

    def free_count(self, name: str, exclude_deck: str | None = None) -> int:
        key = card_key(name)
        return max(self.owned.get(key, 0) - self.used(exclude_deck).get(key, 0), 0)

    def overcommitted(self) -> dict[str, tuple[int, dict[str, int]]]:
        """Cards whose active-deck usage exceeds owned copies (basics excluded)."""
        result = {}
        for key, used in self.used().items():
            if key in BASICS or used <= self.owned.get(key, 0):
                continue
            result[key] = (self.owned.get(key, 0), {d: c[key] for d, c in self.decks.items() if key in c})
        return result

    def duplicated_decks(self, share: float = 0.5) -> dict[str, int]:
        """Active decks that look entered into the collection twice, with their suspect card count.

        A card is suspect when it has a row with a blank purchase price and more copies than that row; a deck is
        flagged when at least `share` of its non-basic cards are suspect."""
        result = {}
        for deck, cards in self.decks.items():
            names = [k for k in cards if k not in BASICS]
            hits = sum(1 for k in names if 0 < self.suspect.get(k, 0) < self.owned.get(k, 0))
            if names and hits / len(names) >= share:
                result[deck] = hits
        return result


def dedupe_rows(rows: list[dict], decks: dict[str, Counter]) -> tuple[list[dict], int]:
    """Drop suspect duplicate rows for cards in the given decks, up to each deck's copy count."""
    need: Counter = Counter()
    for cards in decks.values():
        need.update({k: q for k, q in cards.items() if k not in BASICS})
    kept, removed = [], 0
    for row in rows:
        k = card_key(row_name(row))
        if is_suspect(row) and need[k] > 0:
            qty = int(row.get("Quantity") or 1)
            take = min(qty, need[k])
            need[k] -= take
            removed += take
            if qty == take:
                continue
            row = {**row, "Quantity": str(qty - take)}
        kept.append(row)
    return kept, removed


def row_name(row: dict) -> str:
    return (row.get("English Name") or row.get("Card Name") or "").strip()


def is_suspect(row: dict) -> bool:
    return not (row.get("Purchase Price (USD)") or "").strip()


def load_collection(collection_path: Path | None = None, decks_dir: Path = DECKS_DIR) -> Collection:
    collection_path = collection_path or COLLECTION_PATH
    if not collection_path.exists():
        raise SystemExit(
            f"Collection not found at {collection_path}. Export it from Mythic Tools as CSV and save it there."
        )
    col = Collection(path=collection_path)
    with collection_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = row_name(row)
            if not name:
                continue
            key = card_key(name)
            col.owned[key] += int(row.get("Quantity") or 1)
            if is_suspect(row):
                col.suspect[key] += int(row.get("Quantity") or 1)
            col.names.setdefault(key, name)
            finish = "" if (row.get("Finish") or "nonfoil") == "nonfoil" else f" {row['Finish']}"
            where = f" in {row['Container Name']}" if row.get("Container Name") else ""
            col.printings.setdefault(key, []).append(
                f"{(row.get('Set Code') or '?').upper()} #{row.get('Collector Number') or '?'}{finish}{where}"
            )
            if TOKEN_SET.match(row.get("Set Code") or "") or name.endswith(" Emblem"):
                col.tokens.add(key)
    # Cards in the export that belong to someone else, as "<qty> <name>  # note" lines. With "@<deck>" the
    # copies stay in the collection but only that deck can use them.
    if NOT_MINE_PATH.exists():
        for line in NOT_MINE_PATH.read_text(encoding="utf-8").splitlines():
            text = line.split("#")[0]
            owner = re.search(r"\s@(\S+)", text)
            parsed = parse_deck_line(re.sub(r"\s@\S+", "", text))
            if not parsed:
                continue
            key = card_key(parsed[1])
            if owner:
                col.reserved.setdefault(owner.group(1), Counter())[key] += parsed[0]
            else:
                col.owned[key] = max(0, col.owned[key] - parsed[0])
                col.suspect[key] = min(col.suspect[key], col.owned[key])
    for path in sorted(decks_dir.glob("*/deck.txt")):
        col.decks[path.parent.name] = load_deck(path, col.names)
    return col


def deck_name_for(path: str | Path) -> str:
    """Map a config, csv or txt path to its deck name, the folder of decks/<name>/deck.txt."""
    path = Path(path)
    if path.name == "deck.txt":
        return path.parent.name
    stem = path.stem
    return stem[: -len("_config")] if stem.endswith("_config") else stem


def set_collection_path(path: str | Path | None) -> None:
    """Point every later load_collection() call at another export, such as a cleaned copy."""
    global COLLECTION_PATH
    if path:
        COLLECTION_PATH = Path(path)


def warn_duplicates(col: Collection, file=None) -> None:
    dupes = col.duplicated_decks()
    if not dupes:
        return
    print("Warning: these active decks look entered into the collection twice, so their cards count as free:",
          file=file)
    for deck, hits in dupes.items():
        print(f"  decks/{deck}/deck.txt: {hits} cards with an extra blank-purchase-price row", file=file)
    print("  Remove the duplicates in Mythic Tools and re-export, or use a cleaned copy:\n"
          "  python3 ./scripts/collection.py --write-clean tmp/collection_clean.csv"
          " then pass --collection tmp/collection_clean.csv", file=file)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lookup", metavar="NAME", action="append", help="Show owned, in-deck and free copies")
    parser.add_argument("--summary", action="store_true", help="Show collection and active deck totals")
    parser.add_argument("--collection", help=f"Collection CSV to read (default {COLLECTION_PATH})")
    parser.add_argument("--write-clean", metavar="PATH",
                        help="Write a copy of the collection without the duplicate rows of double-entered decks")
    args = parser.parse_args()

    set_collection_path(args.collection)
    col = load_collection()
    if args.write_clean:
        dupes = col.duplicated_decks()
        with col.path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        rows, removed = dedupe_rows(rows, {d: col.decks[d] for d in dupes})
        out = Path(args.write_clean)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        print(f"Removed {removed} duplicate copies from {', '.join(dupes) or 'no decks'}. Wrote {out}")
        return
    if args.lookup:
        for name in args.lookup:
            key = card_key(name)
            owned = col.owned.get(key, 0)
            in_decks = {d: c[key] for d, c in col.decks.items() if key in c}
            label = col.names.get(key, name)
            usage = ", ".join(f"{d} x{n}" for d, n in in_decks.items()) or "none"
            reserved = ", ".join(f"{d} x{c[key]}" for d, c in col.reserved.items() if key in c)
            print(f"{label}: owned {owned}, in decks [{usage}], free {col.free_count(name)}"
                  + (f", reserved for [{reserved}]" if reserved else ""))
        return

    print(f"Collection: {sum(col.owned.values())} cards, {len(col.owned)} unique ({col.path})")
    print(f"Free for new decks: {sum(col.free().values())} cards, {len(col.free())} unique")
    for deck, cards in col.decks.items():
        missing = [k for k, n in cards.items() if k not in BASICS and col.owned.get(k, 0) < n]
        print(f"  decks/{deck}/deck.txt: {sum(cards.values())} cards, {len(missing)} not in collection")
    over = col.overcommitted()
    if over:
        print("\nOver-committed (used in active decks more times than owned):")
        for key, (owned, decks) in sorted(over.items()):
            print(f"  {col.names.get(key, key)}: owned {owned}, used {decks}")
    if col.duplicated_decks():
        print()
        warn_duplicates(col)


if __name__ == "__main__":
    main()
