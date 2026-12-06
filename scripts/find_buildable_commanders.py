#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Rank owned commanders by how much of their EDHREC card pool, and of their theme, is already owned."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from collection import card_key, load_collection, set_collection_path, warn_duplicates

INDEX_PATH = Path("data/scryfall/default-cards-index.json")
SET_TYPES_PATH = Path("data/scryfall/set-types.json")
EDHREC_DIR = Path("data/edhrec")
EDHREC_URL = "https://json.edhrec.com/pages/commanders/{slug}.json"
AVERAGE_URL = "https://json.edhrec.com/pages/average-decks/{slug}.json"
TOP_URL = "https://json.edhrec.com/pages/{page}.json"
EXPENSIVE = 5.0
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


MECHANIC_PATTERNS = {
    "+1/+1 counters": r"\+1/\+1 counter",
    "-1/-1 counters": r"-1/-1 counter",
    "proliferate": r"proliferate",
    "tokens": r"create[^.]*token",
    "lifegain": r"gains? (\d+|x|that much)? ?life|you gain life|lifelink",
    "life loss": r"(each opponent|target player|that player) loses",
    "sacrifice": r"sacrifices? (a|an|another|two|x|\w+) [^.]*?(creature|artifact|permanent)s?",
    "death": r"\bdies\b|put into a graveyard from the battlefield",
    "landfall": r"landfall|lands? (you control )?enters?|play an additional land|lands you control",
    "graveyard": r"from (your|a) graveyard|in your graveyard",
    "self-mill": r"\bmills?\b|put the top [^.]* into your graveyard",
    "spells": r"instant or sorcery|noncreature spell|whenever you cast",
    "equipment": r"\bequip|equipped",
    "auras": r"\baura|enchanted creature",
    "artifacts": r"\bartifacts?\b",
    "enchantments": r"\benchantments?\b",
    "attacking": r"whenever [^.]* attacks|attacking creatures?|combat damage to (a|that) player",
    "extra combat": r"additional combat",
    "treasure": r"\btreasure",
    "food": r"\bfood\b",
    "clues": r"\bclue",
    "blink": r"exile [^.]*return (it|that card|them|those cards) to the battlefield",
    "draw triggers": r"whenever you draw",
    "legends": r"\blegendary\b|\bhistoric\b",
    "toughness": r"\btoughness\b|defender",
    "big power": r"power \d+ or greater|greatest power|power greater",
    "untap": r"\buntap (target|all|each|another|up to)",
    "discard": r"\bdiscards?\b",
    "burn": r"damage to each (opponent|player)",
    "copy": r"\bcop(y|ies)\b",
    "mana": r"add \{|add (one|two|three|x) mana|mana of any",
    "flash/instant speed": r"\bflash\b",
}
MECHANIC_RES = {name: re.compile(pattern) for name, pattern in MECHANIC_PATTERNS.items()}
CARD_TYPES = ("Artifact", "Enchantment", "Instant", "Sorcery", "Planeswalker", "Equipment", "Aura", "Saga", "Vehicle", "Legendary")
IRREGULAR_PLURALS = {"Elf": "Elves", "Dwarf": "Dwarves", "Wolf": "Wolves", "Werewolf": "Werewolves", "Mouse": "Mice",
                     "Fungus": "Fungi", "Ox": "Oxen", "Thief": "Thieves", "Octopus": "Octopuses", "Child": "Children"}
# A theme needs this share of the commander's synergy and twice its base rate; rarer themes weigh more.
MIN_FEATURE_SHARE = 0.12
MIN_FEATURE_LIFT = 2.0
COMMANDER_FEATURE_WEIGHT = 0.25
# A card is on theme when it scores at least the lower quartile of the commander's top synergy cards.
THEME_REFERENCE_RECS = 40
THEME_QUANTILE = 0.25
MIN_THEME_SCORE = 1.0
THEME_TARGET = 40


class ThemeMatcher:
    """Describes cards as creature-type, keyword, card-type and mechanic features to compare them with a commander's theme."""

    def __init__(self, index: dict[str, dict]):
        self.index = index
        types: set[str] = set()
        for card in index.values():
            for face in card.get("type_line", "").split(" // "):
                if ("Creature" in face or "Kindred" in face) and "—" in face:
                    types.update(face.split("—", 1)[1].split())
        types = {t for t in types if t.isalpha() and len(t) > 2 and t not in {"The", "And", "Biggest"}}
        types -= {self.plural(t) for t in types}
        self.type_res = {t: re.compile(rf"\b({re.escape(t)}|{re.escape(self.plural(t))})\b") for t in types}
        self.cache: dict[str, frozenset[str]] = {}
        legal = [c for c in index.values() if c.get("commander_legal") and "Land" not in c.get("type_line", "")]
        counts = Counter(f for c in legal for f in self.features(c))
        self.baseline = {f: n / len(legal) for f, n in counts.items()}

    @staticmethod
    def plural(word: str) -> str:
        if word in IRREGULAR_PLURALS:
            return IRREGULAR_PLURALS[word]
        return word + ("es" if word.endswith(("s", "x", "ch", "sh")) else "s")

    def features(self, card: dict) -> frozenset[str]:
        name = card["name"]
        if name in self.cache:
            return self.cache[name]
        feats: set[str] = set()
        type_line = card.get("type_line", "")
        for face in type_line.split(" // "):
            if "—" in face and ("Creature" in face or "Kindred" in face):
                feats.update(f"type:{t}" for t in face.split("—", 1)[1].split() if t in self.type_res)
        feats.update(f"card:{t}" for t in CARD_TYPES if t in type_line)
        feats.update(f"kw:{k}" for k in card.get("keywords", []))
        text = card.get("oracle_text", "")
        for part in name.split(" // "):
            text = text.replace(part, "CARDNAME").replace(part.split(",")[0], "CARDNAME")
        feats.update(f"type:{t}" for t, pattern in self.type_res.items() if t in text and pattern.search(text))
        lower = text.lower()
        feats.update(f"mech:{m}" for m, pattern in MECHANIC_RES.items() if pattern.search(lower))
        self.cache[name] = frozenset(feats)
        return self.cache[name]

    def profile(self, commander: dict, recs: list[dict]) -> dict[str, float]:
        """Feature weights: the share of the commander's positive EDHREC synergy carried by each feature."""
        share: Counter = Counter()
        total = 0.0
        for rec in recs:
            card = self.index.get(key(rec["name"]))
            if not card or rec["synergy"] <= 0 or "Land" in card.get("type_line", "").split(" // ")[0]:
                continue
            total += rec["synergy"]
            for f in self.features(card):
                share[f] += rec["synergy"]
        total = total or 1.0
        weights = {}
        for f, value in share.items():
            fraction = value / total
            lift = fraction / max(self.baseline.get(f, 0.0), 0.002)
            if fraction >= MIN_FEATURE_SHARE and lift >= MIN_FEATURE_LIFT:
                weights[f] = round(fraction * math.log2(lift), 3)
        for f in self.features(commander):
            fraction = share[f] / total
            lift = fraction / max(self.baseline.get(f, 0.0), 0.002)
            if fraction >= MIN_FEATURE_SHARE / 2 and lift >= MIN_FEATURE_LIFT:
                weights[f] = max(weights.get(f, 0.0), round(COMMANDER_FEATURE_WEIGHT * math.log2(lift), 3))
        return weights

    def score(self, card: dict, profile: dict[str, float]) -> float:
        return round(sum(profile.get(f, 0.0) for f in self.features(card)), 3)

    def threshold(self, recs: list[dict], profile: dict[str, float]) -> float:
        """Theme score a card needs, set by how the commander's own top synergy cards score."""
        top = sorted((r for r in recs if r["synergy"] > 0), key=lambda r: -r["synergy"])
        scores = []
        for rec in top:
            card = self.index.get(key(rec["name"]))
            if card and "Land" not in card.get("type_line", "").split(" // ")[0]:
                scores.append(self.score(card, profile))
            if len(scores) >= THEME_REFERENCE_RECS:
                break
        if not scores:
            return float("inf")
        scores.sort()
        return max(scores[int(len(scores) * THEME_QUANTILE)], MIN_THEME_SCORE)

    @staticmethod
    def describe(profile: dict[str, float], limit: int = 6) -> str:
        names: list[str] = []
        for f, _ in sorted(profile.items(), key=lambda kv: -kv[1]):
            label = f.split(":", 1)[1].lower()
            if label not in names:
                names.append(label)
        return ", ".join(names[:limit])


def front(name: str) -> str:
    return name.split(" // ")[0].strip()


def key(name: str) -> str:
    return card_key(name)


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


def load_available(index: dict[str, dict], include_deck_cards: bool) -> tuple[dict[str, dict], list[str], set[str], Counter]:
    """Index entries for collection cards not committed to an active deck, cards owned from a Commander precon set,
    and the free copy counts."""
    col = load_collection()
    warn_duplicates(col, sys.stderr)
    counts = col.owned if include_deck_cards else col.free()
    available = {k: index[k] for k in counts if k in index}
    unknown = [col.names.get(k, k) for k in counts if k not in index and k not in col.tokens]
    if not SET_TYPES_PATH.exists():
        raise SystemExit("Set types missing. Re-run build_bulk_index.py.")
    set_types = json.loads(SET_TYPES_PATH.read_text(encoding="utf-8"))
    precon = {
        k for k, printings in col.printings.items()
        if any(set_types.get(p.split(" ", 1)[0].lower()) == "commander" for p in printings)
    }
    return available, unknown, precon, counts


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


def fetch_cached(url: str, path: Path, refresh: bool, max_age: timedelta, delay: float) -> dict | None:
    """Fetch an EDHREC JSON page through an on-disk cache; None when the page doesn't exist."""
    if path.exists() and not refresh:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if datetime.now(timezone.utc) - datetime.fromisoformat(cached["fetched_at"]) < max_age:
            return cached.get("payload")
    payload = None
    request = Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            if exc.code in (403, 404):
                break
            if exc.code == 429 or exc.code >= 500:
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except URLError:
            time.sleep(5 * (attempt + 1))
    time.sleep(delay)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": datetime.now(timezone.utc).isoformat(), "payload": payload}), encoding="utf-8")
    return payload


def popular_commanders(periods: list[str], count: int, refresh: bool, max_age: timedelta, delay: float) -> list[str]:
    """EDHREC's top `count` commanders for each period (year, month, week), in rank order without repeats.

    The first page holds 100 commanders; later pages are followed through its `more` links."""
    names: dict[str, None] = {}
    for period in periods:
        page_path, taken, n = f"commanders/{period}", 0, 0
        while page_path and taken < count:
            page = fetch_cached(TOP_URL.format(page=page_path), EDHREC_DIR / f"_top_{period}_{n}.json", refresh, max_age, delay) or {}
            lists = page.get("container", {}).get("json_dict", {}).get("cardlists") or [page]
            page_path = None
            for cardlist in lists:
                for view in cardlist.get("cardviews", [])[: count - taken]:
                    names.setdefault(view["name"])
                    taken += 1
                page_path = page_path or (cardlist.get("more") or "").removesuffix(".json") or None
            n += 1
    return list(names)


def average_deck(name: str, refresh: bool, max_age: timedelta, delay: float) -> list[tuple[str, int]]:
    """EDHREC's average deck for a commander as (card, quantity), commander included."""
    slug = edhrec_slug(name)
    page = fetch_cached(AVERAGE_URL.format(slug=slug), EDHREC_DIR / "average" / f"{slug}.json", refresh, max_age, delay)
    deck = (page or {}).get("deck") or {}
    cards = [(c, q) for group in (deck.get("cards") or {}).values() for c, q in group]
    return cards + [(c, 1) for c in deck.get("commander", [])] if cards else []


def card_price(info: dict | None) -> float:
    try:
        return float((info or {}).get("price_usd") or 0)
    except ValueError:
        return 0.0


def cost_to_finish(deck: list[tuple[str, int]], counts: Counter, index: dict[str, dict]) -> dict:
    """What it costs to build an average deck from free copies: cards to buy, total, and the share over $5."""
    owned = total = buy = 0
    nonbasic = 0
    expensive: list[tuple[float, str]] = []
    for name, qty in deck:
        if front(name) in BASICS:
            continue
        nonbasic += qty
        have = min(qty, counts.get(key(name), 0))
        owned += have
        need = qty - have
        if need <= 0:
            continue
        price = card_price(index.get(key(name)))
        total += price * need
        buy += need
        if price > EXPENSIVE:
            expensive.append((price * need, name))
    expensive.sort(reverse=True)
    over = sum(p for p, _ in expensive)
    return {
        "avg_owned": f"{owned}/{nonbasic}", "buy": buy, "cost": round(total, 2), "over5": len(expensive),
        "over5_cost": round(over, 2), "base_cost": round(total - over, 2),
        "expensive": "; ".join(f"{n} ${p:.0f}" for p, n in expensive),
    }


def rec_weight(rec: dict) -> float:
    return rec["inclusion"] + max(rec["synergy"], 0.0)


def commander_pool(name: str, card: dict, available: dict[str, dict]) -> list[str]:
    identity = set(card.get("color_identity", []))
    return [
        k for k, c in available.items()
        if k != key(name) and set(c.get("color_identity", [])) <= identity and c.get("commander_legal")
        and front(c["name"]) not in BASICS
    ]


def blended_fit(coverage: float, theme: int) -> float:
    return round(0.5 * coverage + 0.5 * min(theme / THEME_TARGET, 1.0), 3)


def score_commander(name: str, card: dict, available: dict[str, dict], pool_cats: dict[str, set[str]], edh: dict | None,
                    matcher: ThemeMatcher, precon: bool) -> dict:
    identity = set(card.get("color_identity", []))
    pool = commander_pool(name, card, available)
    counts = Counter(cat for k in pool for cat in pool_cats[k])
    row = {
        "commander": card["name"],
        "colors": "".join(sorted(identity)) or "C",
        "pool": len(pool),
        "lands": counts["land"],
        **{cat: counts[cat] for cat in MINIMUMS},
        "short": ",".join(cat for cat, minimum in MINIMUMS.items() if counts[cat] < minimum),
        "precon": precon,
        "edhrec_decks": 0, "recs": 0, "owned_recs": 0, "owned_high_synergy": 0, "coverage": 0.0,
        "theme": 0, "theme_off_list": 0, "fit": 0.0, "theme_profile": "", "tags": "",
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
        profile = matcher.profile(card, recs)
        rec_keys = {key(r["name"]) for r in recs}
        cutoff = matcher.threshold(recs, profile)
        on_theme = [k for k in pool if matcher.score(available[k], profile) >= cutoff]
        row.update(
            theme=len(on_theme),
            theme_off_list=sum(1 for k in on_theme if k not in rec_keys),
            fit=blended_fit(row["coverage"], len(on_theme)),
            theme_profile=matcher.describe(profile),
        )
    return row


def commander_detail(name: str, card: dict, available: dict[str, dict], index: dict[str, dict], edh: dict | None,
                     matcher: ThemeMatcher, output: Path, cost: dict | None = None) -> None:
    if not edh:
        raise SystemExit(f"No EDHREC data for {name} (slug {edhrec_slug(name)}).")
    profile = matcher.profile(card, edh["recs"])
    cutoff = matcher.threshold(edh["recs"], profile)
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
            "Theme": matcher.score(info, profile) if info else 0.0,
            "Category": ",".join(sorted(categories(info))) if info else "",
            "Mana Value": info.get("cmc", ""),
            "Price": info.get("price_usd", ""),
            "Type": info.get("type_line", ""),
        })
    rec_keys = {key(r["Card"]) for r in rows}
    theme_rows = []
    for k in commander_pool(name, card, available):
        info = available[k]
        theme = matcher.score(info, profile)
        if k in rec_keys or theme < cutoff:
            continue
        theme_rows.append({
            "Card": info["name"], "Available": True, "Section": "Theme match", "Synergy": "", "Inclusion": "",
            "Theme": theme, "Category": ",".join(sorted(categories(info))), "Mana Value": info.get("cmc", ""),
            "Price": info.get("price_usd", ""), "Type": info.get("type_line", ""),
        })
    rows.sort(key=lambda r: (not r["Available"], -(r["Inclusion"] + max(r["Synergy"], 0))))
    theme_rows.sort(key=lambda r: -r["Theme"])
    rows += theme_rows
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    have = [r for r in rows if r["Available"]]
    print(f"{card['name']} — {edh.get('num_decks', 0)} EDHREC decks; tags: {', '.join(edh.get('tags', []))}")
    recommended = [r for r in rows if r["Section"] != "Theme match"]
    print(f"Owned & available: {sum(r['Available'] for r in recommended)}/{len(recommended)} recommended cards,"
          f" plus {len(theme_rows)} owned on-theme cards EDHREC doesn't list. Full list: {output}")
    print("Theme: " + ", ".join(f"{f.split(':', 1)[1]} {w:.2f}" for f, w in sorted(profile.items(), key=lambda kv: -kv[1]))
          + f" (on-theme cutoff {cutoff:.2f})\n")
    print("Top owned recommendations:")
    for r in [r for r in have if r["Section"] != "Theme match"][:25]:
        print(f"  {r['Card']:40} syn {r['Synergy']:+.2f} incl {r['Inclusion']:.0%}  [{r['Category'] or r['Section']}]")
    print("\nOwned on-theme cards not on EDHREC's list:")
    for r in theme_rows[:25]:
        print(f"  {r['Card']:40} theme {r['Theme']:.2f}  [{r['Category'] or r['Type']}]")
    budget = [r for r in rows if not r["Available"] and r["Price"] and float(r["Price"]) <= 1.0]
    print("\nHigh-value missing cards at or under $1:")
    for r in budget[:15]:
        print(f"  {r['Card']:40} syn {r['Synergy']:+.2f} incl {r['Inclusion']:.0%}  ${r['Price']}")
    if cost:
        print(f"\nCost to finish EDHREC's average deck: ${cost['cost']:.2f} for {cost['buy']} cards"
              f" (own {cost['avg_owned']} non-basic). Without the {cost['over5']} cards over ${EXPENSIVE:.0f}:"
              f" ${cost['base_cost']:.2f}")
        for item in cost["expensive"].split("; ") if cost["expensive"] else []:
            print(f"  {item}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commander", help="Show a detailed owned/missing report for one commander")
    parser.add_argument("--top", type=int, default=25, help="Rows to print in the ranking (default 25)")
    parser.add_argument("--output", default="tmp/buildable_commanders.csv", help="Ranking CSV path")
    parser.add_argument("--include-deck-cards", action="store_true", help="Treat cards in active decks (decks/*/deck.txt) as available")
    parser.add_argument("--no-edhrec", action="store_true", help="Skip EDHREC and rank by local pool only")
    parser.add_argument("--refresh-edhrec", action="store_true", help="Ignore the EDHREC cache")
    parser.add_argument("--max-age-days", type=int, default=21, help="EDHREC cache lifetime (default 21)")
    parser.add_argument("--delay", type=float, default=0.6, help="Seconds between EDHREC requests (default 0.6)")
    parser.add_argument("--min-decks", type=int, default=25, help="Rank commanders with fewer EDHREC decks last")
    parser.add_argument("--include-precon", action="store_true", help="Rank commanders whose owned copy came from a Commander precon")
    parser.add_argument("--sort", choices=["fit", "coverage", "theme", "cost"], default="fit",
                        help="Ranking order (default fit; cost implies --cost and sorts cheapest first)")
    parser.add_argument("--collection", help="Collection CSV to read instead of collection/collection.csv")
    parser.add_argument("--popular", nargs="?", const="year,month", metavar="PERIODS",
                        help="Rank EDHREC's top commanders (default periods year,month) instead of owned ones")
    parser.add_argument("--popular-count", type=int, default=100, metavar="N",
                        help="How many top commanders to take from each --popular period (default 100)")
    parser.add_argument("--cost", action="store_true",
                        help="Add the cost to finish each commander's EDHREC average deck from free cards")
    parser.add_argument("--budget", type=float, metavar="USD",
                        help="With cost: only show commanders whose cost without cards over $5 fits this budget")
    args = parser.parse_args()
    if args.budget is not None or args.sort == "cost":
        args.cost = True

    set_collection_path(args.collection)
    index = load_index()
    available, unknown, precon, counts = load_available(index, args.include_deck_cards)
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
        edh = fetch_edhrec(card["name"], args.refresh_edhrec, max_age, args.delay)
        deck = average_deck(card["name"], args.refresh_edhrec, max_age, args.delay)
        cost = cost_to_finish(deck, counts, index) if deck else None
        commander_detail(card["name"], card, available, index, edh, ThemeMatcher(index), output, cost)
        return

    matcher = ThemeMatcher(index)
    pool_cats = {k: categories(c) for k, c in available.items()}
    skipped: list[str] = []
    if args.popular:
        names = popular_commanders([p.strip() for p in args.popular.split(",")], args.popular_count,
                                   args.refresh_edhrec, max_age, args.delay)
        commanders = [index[key(n)] for n in names if key(n) in index]
    else:
        commanders = sorted((c for c in available.values() if is_commander(c)), key=lambda c: c["name"])
        skipped = [c["name"] for c in commanders if key(c["name"]) in precon]
        if not args.include_precon:
            commanders = [c for c in commanders if key(c["name"]) not in precon]
    rows = []
    for i, card in enumerate(commanders, 1):
        if i % 50 == 0:
            print(f"  scored {i}/{len(commanders)} commanders", file=sys.stderr, flush=True)
        name = card["name"]
        row = score_commander(name, card, available, pool_cats, edh_for(name), matcher, key(name) in precon)
        row["owned"] = key(name) in available
        row["commander_price"] = card_price(card)
        if args.cost:
            deck = average_deck(name, args.refresh_edhrec, max_age, args.delay)
            row.update(cost_to_finish(deck, counts, index) if deck else {
                "avg_owned": "", "buy": "", "cost": "", "over5": "", "over5_cost": "", "base_cost": "", "expensive": ""})
        rows.append(row)

    if args.cost:
        rows = [r for r in rows if r["cost"] != ""] + [r for r in rows if r["cost"] == ""]
    if args.budget is not None:
        rows = [r for r in rows if r["cost"] != "" and r["base_cost"] <= args.budget]
    if args.no_edhrec:
        rows.sort(key=lambda r: (not r["short"], r["pool"]), reverse=True)
    elif args.sort == "cost":
        rows.sort(key=lambda r: (r["edhrec_decks"] < args.min_decks, r["cost"] == "", r["cost"] or 0))
    else:
        rows.sort(key=lambda r: (r["edhrec_decks"] >= args.min_decks, r[args.sort], r["coverage"], r["pool"]), reverse=True)
    if not rows:
        raise SystemExit("No commanders matched.")
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    missing = sum(1 for r in rows if not r["recs"])
    print(f"{len(available)} available cards, {len(commanders)} commanders, {missing} without EDHREC data. Wrote {output}")
    if skipped and not args.include_precon:
        print(f"Skipped {len(skipped)} precon commanders (--include-precon to rank them).")
    extra_head = f" {'Own':>3} {'$Cmd':>6}" if args.popular else ""
    if args.cost:
        extra_head += f" {'Buy':>3} {'Cost':>7} {'>$5':>3} {'w/o>$5':>7}"
    print(f"\n{'Commander':42} {'CI':5} {'Fit':>4} {'Cover':>5} {'Theme':>5} {'OffList':>7} {'HiSyn':>5} {'Decks':>6}"
          f"{extra_head}  Short  Theme profile")
    for r in rows[: args.top]:
        extra = ""
        if args.popular:
            owned = "pre" if r["owned"] and r["precon"] else ("yes" if r["owned"] else "-")
            extra += f" {owned:>3} {r['commander_price']:6.2f}"
        if args.cost:
            extra += (f" {r['buy']:>3} {r['cost']:7.2f} {r['over5']:>3} {r['base_cost']:7.2f}" if r["cost"] != ""
                      else f" {'-':>3} {'-':>7} {'-':>3} {'-':>7}")
        print(
            f"{r['commander'][:42]:42} {r['colors']:5} {r['fit']:4.0%} {r['coverage']:5.0%} {r['theme']:>5} {r['theme_off_list']:>7}"
            f" {r['owned_high_synergy']:>5} {r['edhrec_decks']:>6}{extra}  {r['short'] or '-':6} {r['theme_profile'][:45]}"
        )


if __name__ == "__main__":
    main()
