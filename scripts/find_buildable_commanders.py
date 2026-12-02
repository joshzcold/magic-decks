#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Rank owned commanders by how much of their EDHREC-recommended card pool is already owned."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

OWNED_PATH = Path("data/owned_cards.csv")
INDEX_PATH = Path("data/scryfall/default-cards-index.json")
EDHREC_DIR = Path("data/edhrec")
DECKS_DIR = Path("decks")
EDHREC_URL = "https://json.edhrec.com/pages/commanders/{slug}.json"
USER_AGENT = "MagicDeckBuilder/1.0"
BASICS = {"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"}
MINIMUMS = {"ramp": 10, "draw": 12, "interaction": 10, "wrath": 2}

CATEGORY_PATTERNS = {
    "wrath": re.compile(
        r"(destroy|exile) all|destroy each|each creature gets -|deals? \d+ damage to each creature"
        r"|return all .* to (their|its) owner"
    ),
    "ramp": re.compile(
        r"add \{|add one mana|add .* mana|search your library for (a|up to \w+) (basic )?"
        r"(land|forest|plains|island|swamp|mountain)|treasure token"
        r"|put (a|that) land card .* onto the battlefield"
    ),
    "draw": re.compile(
        r"draw (a|two|three|x|\w+) cards?|draws? cards|investigate|clue token"
        r"|exile the top .* you may (play|cast)"
    ),
    "interaction": re.compile(
        r"(destroy|exile) target|counter target|return target .* (to (its|their) owner|nonland permanent)"
        r"|fights? |deals? (\d+|x|damage equal) .*damage to (any target|target)|target creature gets -"
        r"|gains? (hexproof|indestructible|protection)|tap target"
    ),
}


def front(name: str) -> str:
    return name.split(" // ")[0].strip()


def key(name: str) -> str:
    return front(name).casefold()


def fold(name: str) -> str:
    return unicodedata.normalize("NFKD", key(name)).encode("ascii", "ignore").decode()


def resolve_name(name: str, index: dict[str, dict], folded: dict[str, str]) -> str | None:
    """Map an owned-card name to an index key, tolerating accents the sheet replaced with U+FFFD."""
    if key(name) in index:
        return key(name)
    if "\ufffd" not in name:
        return folded.get(fold(name))
    pattern = re.compile(".".join(re.escape(part) for part in re.split("\ufffd+", key(name))) + "$")
    matches = [k for f, k in folded.items() if pattern.match(f)]
    return matches[0] if len(matches) == 1 else None


def edhrec_slug(name: str) -> str:
    text = unicodedata.normalize("NFKD", front(name)).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9\s-]", "", text.lower())
    return re.sub(r"[\s-]+", "-", text).strip("-")


def categories(card: dict) -> set[str]:
    type_line = card.get("type_line", "").split(" // ")[0]
    if "Land" in type_line:
        return {"land"}
    text = card.get("oracle_text", "").lower()
    return {cat for cat, pattern in CATEGORY_PATTERNS.items() if pattern.search(text)}


def is_commander(card: dict) -> bool:
    type_line = card.get("type_line", "").split(" // ")[0]
    text = card.get("oracle_text", "").lower()
    legendary_creature = "Legendary" in type_line and "Creature" in type_line
    return card.get("commander_legal", False) and (legendary_creature or "can be your commander" in text)


def load_index() -> dict[str, dict]:
    if not INDEX_PATH.exists():
        raise SystemExit("Bulk index missing. Run update_bulk_cache.py and build_bulk_index.py first.")
    index = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    if not any("type_line" in c for c in list(index.values())[:50]):
        raise SystemExit("Bulk index is outdated (no type_line). Re-run build_bulk_index.py.")
    return {key(name): card for name, card in index.items()}


def load_deck_usage() -> Counter:
    used: Counter = Counter()
    for path in DECKS_DIR.glob("*.txt"):
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"(\d+)\s+(.+)", line.strip())
            if match:
                used[key(match.group(2))] += int(match.group(1))
    return used


def load_available(index: dict[str, dict], include_deck_cards: bool) -> tuple[dict[str, dict], list[str]]:
    if not OWNED_PATH.exists():
        raise SystemExit("Owned cards missing. Run fetch_owned_cards.py first.")
    owned: Counter = Counter()
    unknown = []
    folded = {fold(k): k for k in index}
    with OWNED_PATH.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = row.get("Name", "")
            resolved = resolve_name(name, index, folded)
            if resolved is None:
                # Token and emblem printings (T-prefixed set codes) are expected to be missing.
                set_code = row.get("Set code", "")
                if not (len(set_code) == 4 and set_code.startswith("T")) and "Emblem" not in name:
                    unknown.append(name)
                continue
            owned[resolved] += int(row.get("Quantity") or 1)
    used = Counter() if include_deck_cards else load_deck_usage()
    available = {k: index[k] for k, qty in owned.items() if qty - used.get(k, 0) > 0}
    return available, unknown


def fetch_edhrec(name: str, refresh: bool, max_age: timedelta, delay: float) -> dict | None:
    """Return trimmed EDHREC data for a commander, using the on-disk cache when fresh."""
    slug = edhrec_slug(name)
    path = EDHREC_DIR / f"{slug}.json"
    if path.exists() and not refresh:
        cached = json.loads(path.read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(cached["fetched_at"])
        if datetime.now(timezone.utc) - fetched < max_age:
            return cached if cached.get("found") else None

    request = Request(EDHREC_URL.format(slug=slug), headers={"User-Agent": USER_AGENT})
    payload = None
    for attempt in range(4):
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            if exc.code == 404 or exc.code == 403:
                break
            if exc.code == 429 or exc.code >= 500:
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except URLError:
            time.sleep(5 * (attempt + 1))
    time.sleep(delay)

    record: dict = {"slug": slug, "fetched_at": datetime.now(timezone.utc).isoformat(), "found": False}
    container = (payload or {}).get("container", {}).get("json_dict", {})
    if container.get("cardlists"):
        recs: dict[str, dict] = {}
        for cardlist in container["cardlists"]:
            for view in cardlist.get("cardviews", []):
                potential = view.get("potential_decks") or 0
                recs.setdefault(view["name"], {
                    "name": view["name"],
                    "section": cardlist.get("header", ""),
                    "synergy": round(view.get("synergy") or 0.0, 4),
                    "inclusion": round((view.get("num_decks") or 0) / potential, 4) if potential else 0.0,
                })
        record.update(
            found=True,
            num_decks=(container.get("card") or {}).get("num_decks", 0),
            tags=[t["value"] for t in (payload.get("panels") or {}).get("taglinks", [])[:5]],
            recs=list(recs.values()),
        )
    EDHREC_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    return record if record["found"] else None


def rec_weight(rec: dict) -> float:
    return rec["inclusion"] + max(rec["synergy"], 0.0)


def score_commander(name: str, card: dict, available: dict[str, dict], pool_cats: dict[str, set[str]], edh: dict | None) -> dict:
    identity = set(card.get("color_identity", []))
    pool = [
        k for k, c in available.items()
        if k != key(name) and set(c.get("color_identity", [])) <= identity and c.get("commander_legal")
        and front(c["name"]) not in BASICS
    ]
    counts = Counter(cat for k in pool for cat in pool_cats[k])
    row = {
        "commander": card["name"],
        "colors": "".join(sorted(identity)) or "C",
        "pool": len(pool),
        "lands": counts["land"],
        **{cat: counts[cat] for cat in MINIMUMS},
        "short": ",".join(cat for cat, minimum in MINIMUMS.items() if counts[cat] < minimum),
        "edhrec_decks": 0, "recs": 0, "owned_recs": 0, "owned_high_synergy": 0, "coverage": 0.0, "tags": "",
    }
    if edh:
        recs = [r for r in edh["recs"] if front(r["name"]) not in BASICS]
        owned = [r for r in recs if key(r["name"]) in available and key(r["name"]) != key(name)]
        total_weight = sum(rec_weight(r) for r in recs) or 1.0
        row.update(
            edhrec_decks=edh.get("num_decks", 0),
            recs=len(recs),
            owned_recs=len(owned),
            owned_high_synergy=sum(1 for r in owned if r["synergy"] >= 0.3),
            coverage=round(sum(rec_weight(r) for r in owned) / total_weight, 3),
            tags="; ".join(edh.get("tags", [])),
        )
    return row


def commander_detail(name: str, card: dict, available: dict[str, dict], index: dict[str, dict], edh: dict | None, output: Path) -> None:
    if not edh:
        raise SystemExit(f"No EDHREC data for {name} (slug {edhrec_slug(name)}).")
    rows = []
    for rec in edh["recs"]:
        if front(rec["name"]) in BASICS or key(rec["name"]) == key(name):
            continue
        info = index.get(key(rec["name"]), {})
        rows.append({
            "Card": rec["name"],
            "Available": key(rec["name"]) in available,
            "Section": rec["section"],
            "Synergy": rec["synergy"],
            "Inclusion": rec["inclusion"],
            "Category": ",".join(sorted(categories(info))) if info else "",
            "Mana Value": info.get("cmc", ""),
            "Price": info.get("price_usd", ""),
            "Type": info.get("type_line", ""),
        })
    rows.sort(key=lambda r: (not r["Available"], -(r["Inclusion"] + max(r["Synergy"], 0))))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    have = [r for r in rows if r["Available"]]
    print(f"{card['name']} — {edh.get('num_decks', 0)} EDHREC decks; tags: {', '.join(edh.get('tags', []))}")
    print(f"Owned & available: {len(have)}/{len(rows)} recommended cards. Full list: {output}\n")
    print("Top owned recommendations:")
    for r in have[:25]:
        print(f"  {r['Card']:40} syn {r['Synergy']:+.2f} incl {r['Inclusion']:.0%}  [{r['Category'] or r['Section']}]")
    budget = [r for r in rows if not r["Available"] and r["Price"] and float(r["Price"]) <= 1.0]
    print("\nHigh-value missing cards at or under $1:")
    for r in budget[:15]:
        print(f"  {r['Card']:40} syn {r['Synergy']:+.2f} incl {r['Inclusion']:.0%}  ${r['Price']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commander", help="Show a detailed owned/missing report for one commander")
    parser.add_argument("--top", type=int, default=25, help="Rows to print in the ranking (default 25)")
    parser.add_argument("--output", default="tmp/buildable_commanders.csv", help="Ranking CSV path")
    parser.add_argument("--include-deck-cards", action="store_true", help="Treat cards in decks/*.txt as available")
    parser.add_argument("--no-edhrec", action="store_true", help="Skip EDHREC and rank by local pool only")
    parser.add_argument("--refresh-edhrec", action="store_true", help="Ignore the EDHREC cache")
    parser.add_argument("--max-age-days", type=int, default=21, help="EDHREC cache lifetime (default 21)")
    parser.add_argument("--delay", type=float, default=0.6, help="Seconds between EDHREC requests (default 0.6)")
    parser.add_argument("--min-decks", type=int, default=25, help="Rank commanders with fewer EDHREC decks last")
    args = parser.parse_args()

    index = load_index()
    available, unknown = load_available(index, args.include_deck_cards)
    if unknown:
        print(f"Warning: {len(unknown)} owned cards not in bulk index: {', '.join(unknown)}", file=sys.stderr)
    max_age = timedelta(days=args.max_age_days)

    def edh_for(name: str) -> dict | None:
        return None if args.no_edhrec else fetch_edhrec(name, args.refresh_edhrec, max_age, args.delay)

    if args.commander:
        card = index.get(key(args.commander))
        if not card:
            raise SystemExit(f"Unknown card: {args.commander}")
        output = Path("tmp") / f"{edhrec_slug(card['name']).replace('-', '_')}_edhrec.csv"
        commander_detail(card["name"], card, available, index, fetch_edhrec(card["name"], args.refresh_edhrec, max_age, args.delay), output)
        return

    pool_cats = {k: categories(c) for k, c in available.items()}
    commanders = sorted((c for c in available.values() if is_commander(c)), key=lambda c: c["name"])
    rows = []
    for i, card in enumerate(commanders, 1):
        if i % 50 == 0:
            print(f"  scored {i}/{len(commanders)} commanders", file=sys.stderr, flush=True)
        rows.append(score_commander(card["name"], card, available, pool_cats, edh_for(card["name"])))

    if args.no_edhrec:
        rows.sort(key=lambda r: (not r["short"], r["pool"]), reverse=True)
    else:
        rows.sort(key=lambda r: (r["edhrec_decks"] >= args.min_decks, r["coverage"], r["owned_recs"], r["pool"]), reverse=True)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    missing = sum(1 for r in rows if not r["recs"])
    print(f"{len(available)} available cards, {len(commanders)} commanders, {missing} without EDHREC data. Wrote {output}\n")
    print(f"{'Commander':42} {'CI':5} {'Cover':>5} {'Owned':>9} {'HiSyn':>5} {'Decks':>6}  Short  Tags")
    for r in rows[: args.top]:
        print(
            f"{r['commander'][:42]:42} {r['colors']:5} {r['coverage']:5.0%} {r['owned_recs']:>4}/{r['recs']:<4}"
            f" {r['owned_high_synergy']:>5} {r['edhrec_decks']:>6}  {r['short'] or '-':6} {r['tags'][:40]}"
        )


if __name__ == "__main__":
    main()
