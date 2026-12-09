#!/usr/bin/env python3
"""Write builds/<deck>/pull.html: a checklist for pulling a deck's cards, sorted the way the collection is stored.

Usage: python3 .claude/skills/deck-view/pull_list.py <deck> [--collection PATH] [--tick NAME_OR_SECTION ...] [--open]
Reads builds/<deck>/pull.txt and deck.csv from deck.py, plus optional bought.txt, missing.txt and swaps.json.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

TYPES = ["Land", "Creature", "Planeswalker", "Battle", "Artifact", "Enchantment", "Instant", "Sorcery", "Other"]
COLOR_WORDS = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}
COLORS = list(COLOR_WORDS.values()) + ["Multicolor", "Colorless"]
STAND_INS, BOUGHT, LANDS, COMMONS, LEGENDARY, UNCOMMON, BOXES, DECKS, BASICS = (
    "Stand-ins (swap out when the real card arrives)", "Just bought", "Bulk: non-basic lands", "Bulk: commons",
    "Bulk: legendary (uncommon and better)", "Bulk: uncommon and better", "Other boxes",
    "Other decks (no free copy elsewhere)", "Basic lands")
SECTIONS = [STAND_INS, BOUGHT, LANDS, COMMONS, LEGENDARY, UNCOMMON, BOXES, DECKS, BASICS]


def lines(path: Path) -> list[str]:
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")] if path.exists() else []


class Cards:
    def __init__(self, deck_csv: Path, collection: Path):
        self.index = json.loads(Path("data/scryfall/default-cards-index.json").read_text(encoding="utf-8"))
        self.rarity, self.container, self.printings = {}, {}, {}
        with collection.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                printing = f'{r["Set Code"].upper()} #{r["Collector Number"]}'
                self.rarity[printing] = r["Rarity"]
                self.container[r["Container Name"]] = r["Container Type"]
                self.printings.setdefault(r["Card Name"], []).append(printing)
        with deck_csv.open(encoding="utf-8") as f:
            self.types = {r["Card"]: self.main_type(r["Type"]) for r in csv.DictReader(f)}

    @staticmethod
    def main_type(type_line: str) -> str:
        front = type_line.split("//")[0]
        return next((t for t in TYPES if t in front), "Other")

    def type(self, name: str) -> str:
        return self.types.get(name) or self.main_type(self.index.get(name, {}).get("type_line", ""))

    def identity(self, name: str) -> list[str]:
        return self.index.get(name, {}).get("color_identity") or []

    def color(self, name: str) -> str:
        ci = self.identity(name)
        return "Colorless" if not ci else COLOR_WORDS[ci[0]] if len(ci) == 1 else "Multicolor"

    def color_name(self, name: str) -> str:
        return "-".join(COLOR_WORDS[c] for c in "WUBRG" if c in self.identity(name)) or "Colorless"

    def legendary(self, name: str) -> bool:
        return "Legendary" in self.index.get(name, {}).get("type_line", "")

    def image(self, name: str, printing: str) -> str:
        m = re.match(r"([A-Z0-9]+) #(\S+)", printing)
        if m:
            return f"https://api.scryfall.com/cards/{m[1].lower()}/{quote(m[2])}?format=image&version=normal"
        return self.index.get(name, {}).get("image_normal") or f"https://api.scryfall.com/cards/named?exact={quote(name)}&format=image&version=normal"


def printing_of(location: str) -> str:
    """'DSK #6 foil in bulk' -> 'DSK #6'."""
    return " ".join(location.split(" in ")[0].split()[:2])


def section_for(cards: Cards, name: str, location: str) -> tuple[int, str]:
    """Where one owned copy lives; lower rank wins. Bulk is split into non-basic lands, commons, legendaries and the rest."""
    container = location.partition(" in ")[2]
    printing = printing_of(location)
    if container == "bulk":
        if cards.type(name) == "Land":
            return 1, LANDS
        if cards.rarity.get(printing) == "common":
            return 1, COMMONS
        return (2, LEGENDARY) if cards.legendary(name) else (3, UNCOMMON)
    if cards.container.get(container) == "deck":
        return 5, DECKS
    return 4, BOXES


def build(deck: str, collection: Path, tick: set[str]) -> Path:
    out = Path("builds") / deck
    cards = Cards(out / "deck.csv", collection)
    bought = set(lines(out / "bought.txt"))
    groups: dict[str, list[tuple[int, str, str]]] = {s: [] for s in SECTIONS}
    for line in (out / "pull.txt").read_text(encoding="utf-8").split("\n\n")[0].splitlines():
        m = re.match(r"(\d+) (.+?)(?:  # (.*))?$", line.strip())
        if not m:
            continue
        qty, name, locs = int(m[1]), m[2], m[3]
        if not locs:
            groups[BASICS].append((qty, name, ""))
            continue
        options = [o.strip() for o in locs.split(";") if not o.strip().startswith("+")]
        section = BOUGHT if name in bought else min(section_for(cards, name, o) for o in options)[1]
        best = [o for o in options if section_for(cards, name, o)[1] == section]
        if section in (BOXES, DECKS):
            hint = "; ".join(best)
        elif section == BOUGHT:
            hint = ""
        else:
            hint = "; ".join(o.split(" in ")[0] + (f" ({cards.rarity.get(printing_of(o), '?')})" if section in (LEGENDARY, UNCOMMON) else "") for o in best)
            if len({section_for(cards, name, o)[1] for o in options if o.endswith(" in bulk")}) > 1:
                hint += " · another copy is in a different bulk pile"
        groups[section].append((qty, name, hint))
    swaps = out / "swaps.json"
    for s in json.loads(swaps.read_text(encoding="utf-8")).get("swaps", []) if swaps.exists() else []:
        if s.get("temporary") and not s.get("applied") and s.get("add"):
            groups[STAND_INS].append((1, s["add"], "; ".join(cards.printings.get(s["add"], [])) + f" · for {s.get('cut', '')}"))

    missing = [l.split("#")[0].strip() + (" — " + l.split("#", 1)[1].strip() if "#" in l else "") for l in lines(out / "missing.txt")]
    html_missing = (f'<section class="miss"><h2>Not found yet <small>({len(missing)})</small></h2><ul>'
                    + "".join(f"<li>{html.escape(x)}</li>" for x in missing) + "</ul></section>") if missing else ""
    total = sum(len(v) for v in groups.values())
    sections = []
    for section, items in groups.items():
        if not items:
            continue
        # Commons are stored by color; everything else by type, sorted by color within each type.
        by_color = section == COMMONS
        rows = ""
        for heading in (COLORS if by_color else TYPES):
            sub = [x for x in items if (cards.color(x[1]) if by_color else ("Land" if section == BASICS else cards.type(x[1]))) == heading]
            if not sub:
                continue
            rows += f"<h3>{heading} <small>({len(sub)})</small></h3>"
            for qty, name, hint in sorted(sub, key=lambda x: (COLORS.index(cards.color(x[1])), cards.color_name(x[1]), x[1])):
                tag = (f"{cards.color_name(name)} {cards.type(name)}" if by_color
                       else cards.color_name(name) if section in (LEGENDARY, UNCOMMON) else "")
                pre = " data-pre" if section in tick or name in tick else ""
                rows += (f'<label><input type="checkbox" data-id="{html.escape(name)}"{pre}>'
                         f'<img loading="lazy" src="{html.escape(cards.image(name, hint))}" alt="">'
                         f'<span class="q">{qty}×</span> <span class="n">{html.escape(name)}</span>'
                         + (f' <span class="t">{tag}</span>' if tag else "")
                         + f' <span class="h">{html.escape(hint)}</span></label>')
        sections.append(f"<section><h2>{section} <small>({len(items)})</small></h2>{rows}</section>")
    page = (Path(__file__).parent / "pull_template.html").read_text(encoding="utf-8")
    page = page.replace("__DECK__", html.escape(deck)).replace("__TOTAL__", str(total)).replace("__BODY__", html_missing + "".join(sections))
    path = out / "pull.html"
    path.write_text(page, encoding="utf-8")
    for section, items in groups.items():
        if items:
            print(f"  {section}: {len(items)}")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("deck", help="Folder name under builds/, after running deck.py")
    parser.add_argument("--collection", default="collection/collection.csv", help="Collection CSV, e.g. tmp/collection_clean.csv")
    parser.add_argument("--tick", action="append", default=[], help="Card or section to tick once on the next page load")
    parser.add_argument("--open", action="store_true", help="Open the page in the default browser")
    args = parser.parse_args()
    if not (Path("builds") / args.deck / "pull.txt").exists():
        sys.exit(f"builds/{args.deck}/pull.txt not found: run scripts/deck.py first")
    path = build(args.deck, Path(args.collection), set(args.tick))
    print(f"Wrote {path}")
    if args.open:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
