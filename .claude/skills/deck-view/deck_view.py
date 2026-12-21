"""Write builds/<deck>/view.html: card images, swap review with accept/reject, and before/after charts.

Usage: python3 .claude/skills/deck-view/deck_view.py [<deck>] [--collection PATH] [--serve] [--port 8765] [--host 127.0.0.1] [--open]
Reads decks/<deck>/deck.txt and goal.md (or builds/<deck>/ for a draft from deck.py) and builds/<deck>/swaps.json (optional).
Every active deck gets a tab. Without a deck name, every deck's page is written.
With --serve the page saves choices to builds/<deck>/decisions.json; read that file back after the user clicks Save.
"""
from __future__ import annotations

import argparse
import functools
import importlib
import json
import re
import sys
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "scripts")
from collection import card_key, load_collection, load_commanders, load_deck, set_collection_path  # noqa: E402
from find_buildable_commanders import categories  # noqa: E402

INDEX_PATH = Path("data/scryfall/default-cards-index.json")
TEMPLATE_PATH = Path(__file__).with_name("template.html")
MINIMUMS = {"lands": 38, "ramp": 10, "draw": 12, "interaction": 10, "wrath": 2}
COLOR_WORDS = {"W": "⚪ White", "U": "🔵 Blue", "B": "⚫ Black", "R": "🔴 Red", "G": "🟢 Green"}
BASIC_TYPES = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}


@functools.cache
def load_index() -> dict[str, dict]:
    index: dict[str, dict] = {}
    for name, card in json.loads(INDEX_PATH.read_text(encoding="utf-8")).items():
        key = card_key(name)
        # Reversible-card printings ("X // X") have no type line; keep the normal printing when both exist.
        if key not in index or not index[key].get("type_line"):
            index[key] = card
    return index


def pips(mana_cost: str) -> dict[str, int]:
    counts = {c: 0 for c in "WUBRG"}
    for symbol in re.findall(r"\{([^}]+)\}", mana_cost.split(" // ")[0]):
        for c in "WUBRG":
            counts[c] += c in symbol.split("/")
    return counts


def produces(card: dict, identity: set[str]) -> list[str]:
    """Colors a land can make; 'any color' lands count as every color in the commander's identity."""
    text = card.get("oracle_text", "")
    colors = {c for c in "WUBRG" if f"{{{c}}}" in text}
    colors |= {c for t, c in BASIC_TYPES.items() if t in card.get("type_line", "")}
    if re.search(r"(one|any) (mana of any|color)", text) and "Spend this mana only" not in text:
        colors |= identity
    return [c for c in "WUBRG" if c in colors]


def card_record(name: str, index: dict, free: dict, identity: set[str]) -> dict:
    key = card_key(name)
    card = index.get(key)
    if not card:
        return {"name": name, "known": False, "cats": [], "cmc": 0, "pips": pips(""), "produces": [], "free": free.get(key, 0)}
    cats = sorted(categories(card))
    return {
        "name": card["name"],
        "known": True,
        "cmc": float(card.get("cmc") or 0),
        "type": card.get("type_line", "").split(" // ")[0],
        "cats": cats,
        "pips": pips(card.get("mana_cost", "")),
        "produces": produces(card, identity) if "land" in cats else [],
        "colors": " ".join(COLOR_WORDS[c] for c in "WUBRG" if c in card.get("color_identity", [])) or "◇ Colorless",
        "img": card.get("image_normal", ""),
        "price": float(card.get("price_usd") or 0),
        "rarity": card.get("rarity", "").capitalize(),
        "text": card.get("oracle_text", ""),
        "free": free.get(key, 0),
    }


def goal_plan(path: Path) -> str:
    if not path.exists():
        return ""
    match = re.search(r"## Plan\s+(.+?)(\n## |\Z)", path.read_text(encoding="utf-8"), re.S)
    return match.group(1).strip().split("\n\n")[0] if match else ""


def goal_steps(path: Path, names: dict[str, str]) -> list[dict]:
    """Plan steps from the numbered "How It Wins" list in goal.md, with the deck's cards each step names."""
    if not path.exists():
        return []
    section = re.search(r"## How It Wins\s+(.+?)(\n## |\Z)", path.read_text(encoding="utf-8"), re.S)
    if not section:
        return []
    patterns = []
    for key, name in names.items():
        full = name.split(" // ")[0]
        forms = {full} | ({full.split(",")[0]} if "," in full and len(full.split(",")[0]) > 3 else set())
        patterns.append((key, re.compile("|".join(rf"(?<!\w){re.escape(f)}(?!\w)" for f in sorted(forms, key=len, reverse=True)))))
    steps = []
    for item in re.findall(r"^\d+\.\s+(.+)$", section.group(1), re.M):
        bold = re.match(r"\*\*(.+?)\*\*:?\s*(.*)", item)
        title, rest = (bold.group(1).rstrip(":"), bold.group(2)) if bold else (item.split(":")[0], item)
        note = rest.split(":")[0].strip() if ":" in rest and len(rest.split(":")[0]) < 90 else ""
        steps.append({"name": title, "note": note, "keys": [k for k, pat in patterns if pat.search(item)]})
    return steps


def deck_dir(deck: str) -> Path:
    """decks/<deck> for a built deck, else builds/<deck> for a draft from deck.py that has a goal.md."""
    built = Path("decks") / deck
    return built if (built / "deck.txt").exists() else Path("builds") / deck


def deck_title(deck: str) -> str:
    goal = deck_dir(deck) / "goal.md"
    if goal.exists():
        first = goal.read_text(encoding="utf-8").splitlines()[0]
        return first.lstrip("# ").removesuffix(": Goal").strip()
    return deck


def open_swaps(deck: str) -> dict[str, int]:
    """Counts of undecided swaps and swaps with a comment waiting on a reply."""
    swaps_path, decisions_path = Path("builds") / deck / "swaps.json", Path("builds") / deck / "decisions.json"
    if not swaps_path.exists():
        return {"pending": 0, "comment": 0}
    swaps = json.loads(swaps_path.read_text(encoding="utf-8")).get("swaps", [])
    decided = json.loads(decisions_path.read_text(encoding="utf-8")).get("swaps", {}) if decisions_path.exists() else {}
    ids = [s.get("id") or str(i + 1) for i, s in enumerate(swaps)]
    statuses = [decided.get(i, {}).get("status", "pending") for i in ids]
    return {"pending": statuses.count("pending"), "comment": statuses.count("comment")}


def tabs() -> list[dict]:
    result = []
    for path in sorted(Path("decks").glob("*/deck.txt")):
        deck = path.parent.name
        title = deck_title(deck)
        result.append({"deck": deck, "label": title.split(",")[0], "open": open_swaps(deck)})
    for path in sorted(Path("builds").glob("*/goal.md")):
        deck = path.parent.name
        if (path.parent / "deck.txt").exists() and not (Path("decks") / deck / "deck.txt").exists():
            result.append({"deck": deck, "label": deck_title(deck).split(",")[0] + " (draft)", "open": open_swaps(deck)})
    return sorted(result, key=lambda t: t["label"].lower())


def find_commanders(title: str, deck_cards: list[str], index: dict) -> list[str]:
    """Commander keys guessed from the goal.md title: an exact card name, or partners named with '&'."""
    if card_key(title) in deck_cards:
        return [card_key(title)]
    found = []
    for part in re.split(r"\s*&\s*|\s+and\s+", title):
        for key in deck_cards:
            type_line = index.get(key, {}).get("type_line", "")
            if "Legendary" in type_line and "Creature" in type_line and index[key]["name"].lower().startswith(part.lower()):
                found.append(key)
                break
    return found


def build(deck: str, collection: str | None) -> Path:
    set_collection_path(collection)
    col = load_collection()
    index = load_index()
    free = col.free(owner=deck)
    deck_path = deck_dir(deck) / "deck.txt"
    if not deck_path.exists():
        raise SystemExit(f"{deck_path} not found")
    out_dir = Path("builds") / deck
    out_dir.mkdir(parents=True, exist_ok=True)
    swaps_path = out_dir / "swaps.json"
    proposal = json.loads(swaps_path.read_text(encoding="utf-8")) if swaps_path.exists() else {}
    decisions_path = out_dir / "decisions.json"
    decisions = json.loads(decisions_path.read_text(encoding="utf-8")) if decisions_path.exists() else {}

    cards_in_deck = load_deck(deck_path)
    title = proposal.get("title") or deck_title(deck)
    listed = [card_key(n) for n in load_commanders(deck_path)]
    commanders = listed or ([card_key(proposal["commander"])] if proposal.get("commander") else find_commanders(title, list(cards_in_deck), index))
    identity = {c for k in commanders for c in index.get(k, {}).get("color_identity", [])} or set("WUBRG")
    names = {card_key(n): n for n in cards_in_deck}
    for swap in proposal.get("swaps", []):
        for side in ("cut", "add"):
            if swap.get(side):
                names.setdefault(card_key(swap[side]), swap[side])
    for swap in proposal.get("swaps", []):
        for option in swap.get("options", []):
            names.setdefault(card_key(option["add"]), option["add"])
    for combo in proposal.get("combos", []):
        for name in combo.get("cards", []):
            names.setdefault(card_key(name), name)
    cards = {key: card_record(index.get(key, {}).get("name", name), index, free, identity) for key, name in names.items()}
    # Rules-text patterns miss some roles (X-damage wipes, edicts), so swaps.json can set a card's categories by hand.
    for name, cats in proposal.get("categories", {}).items():
        record = cards.get(card_key(name))
        if record:
            record["cats"] = sorted(set(cats) | ({"land"} & set(record["cats"])))
    for swap in proposal.get("swaps", []):
        swap["cut_key"] = card_key(swap["cut"]) if swap.get("cut") else None
        swap["add_key"] = card_key(swap["add"]) if swap.get("add") else None
        for option in swap.get("options", []):
            option["add_key"] = card_key(option["add"])
    plan = proposal.get("plan")
    if plan:
        for step in plan:
            step["keys"] = [card_key(n) for n in step.get("cards", [])]
    else:
        plan = goal_steps(deck_dir(deck) / "goal.md", {k: cards[k]["name"] for k in cards})
    combos = proposal.get("combos", [])
    for combo in combos:
        combo["keys"] = [card_key(n) for n in combo.get("cards", [])]
    for swap in proposal.get("swaps", []):
        step = next((s for s in plan if s["name"] == swap.get("step")), None)
        for key in [swap["add_key"]] + [o["add_key"] for o in swap.get("options", [])]:
            if step and key and key not in step["keys"]:
                step["keys"].append(key)

    data = {
        "deck": deck,
        "draft": deck_dir(deck).parts[0] == "builds",
        "title": title,
        "commanders": commanders,
        "tabs": tabs(),
        "goal": goal_plan(deck_dir(deck) / "goal.md"),
        "plan": plan,
        "combos": combos,
        "swaps": proposal.get("swaps", []),
        "cards": cards,
        "list": dict(cards_in_deck),
        "decisions": decisions.get("swaps", {}),
        "minimums": MINIMUMS,
    }
    payload = json.dumps(data).replace("</", "<\\/")
    html = TEMPLATE_PATH.read_text(encoding="utf-8").replace("__DATA__", payload).replace("__TITLE__", data["title"])
    out = out_dir / "view.html"
    out.write_text(html, encoding="utf-8")
    return out


def fresh_module():
    """This file and the scripts it uses, re-imported whenever one changes, so a running server picks up code edits and a rebuilt card index."""
    global _fresh, _fresh_mtime
    sources = [Path(__file__), Path("scripts/collection.py"), Path("scripts/find_buildable_commanders.py"), INDEX_PATH]
    mtime = max(p.stat().st_mtime for p in sources)
    if globals().get("_fresh_mtime") != mtime:
        sys.path.insert(0, str(Path(__file__).parent))
        for name in ("collection", "find_buildable_commanders"):
            importlib.reload(importlib.import_module(name))
        module = importlib.import_module("deck_view")
        _fresh = importlib.reload(module) if globals().get("_fresh") else module
        _fresh_mtime = mtime
    return _fresh


def serve(deck: str, port: int, collection: str | None, open_browser: bool, host: str = "127.0.0.1") -> None:
    decks = {t["deck"] for t in tabs()}

    class Handler(BaseHTTPRequestHandler):
        def route(self) -> tuple[str | None, str]:
            parts = [p for p in self.path.split("?")[0].split("/") if p]
            name = parts[0] if parts and parts[0] in decks else None
            return name, "/".join(parts[1:])

        def do_GET(self) -> None:
            name, rest = self.route()
            if name is None and not self.path.strip("/"):
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", f"/{deck}/")
                self.end_headers()
                return
            if name is None or rest not in ("", "view.html"):
                self.send_error(404)
                return
            body = fresh_module().build(name, collection).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            name, rest = self.route()
            if name is None or rest != "decisions":
                self.send_error(404)
                return
            decisions_path = Path("builds") / name / "decisions.json"
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            body["saved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            decisions_path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
            print(f"saved {decisions_path}", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{'127.0.0.1' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}/{deck}/"
    print(f"Open {url} ; choices save to builds/<deck>/decisions.json", flush=True)
    if open_browser:
        webbrowser.open(url)
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("deck", nargs="?", help="Folder name under decks/ to open first; omit to build every deck")
    parser.add_argument("--collection", help="Collection CSV, e.g. tmp/collection_clean.csv")
    parser.add_argument("--serve", action="store_true", help="Serve the pages locally so Save writes decisions.json")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1", help="Address to bind; 0.0.0.0 serves the page to other devices on the network")
    parser.add_argument("--open", action="store_true", help="Open the page in the default browser")
    args = parser.parse_args()
    all_tabs = tabs()
    first = args.deck or next((t["deck"] for t in all_tabs if t["open"]["pending"]), all_tabs[0]["deck"])
    if args.serve:
        serve(first, args.port, args.collection, args.open, args.host)
        return
    for name in [args.deck] if args.deck else [t["deck"] for t in all_tabs]:
        out = build(name, args.collection)
        print(f"wrote {out}")
    if args.open:
        webbrowser.open((Path("builds") / first / "view.html").resolve().as_uri())


if __name__ == "__main__":
    main()
