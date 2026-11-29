"""
engine/make_cards.py - one-off generator: Card_Database_7WD.xlsx -> engine/cards.json.

Run from the project root (needs `pip install openpyxl`, NOT needed at game time):
    python -m engine.make_cards Card_Database_7WD.xlsx

Every effect/cost string in the spreadsheet is parsed into a structured dict.
An unparseable string raises, so a typo in the spreadsheet can never silently
turn into a card that does nothing.
"""

import json
import re
import sys

import openpyxl

from constants import RAW_MATERIALS, MANUFACTURED_GOODS, MIN_PLAYERS, MAX_PLAYERS

OUTPUT_PATH = "engine/cards.json"
AGE_SHEETS = {1: "Age I Cards", 2: "Age II Cards", 3: "Age III Cards"}
GUILD_SHEET = "Guild Cards (Age III)"
BOARD_SHEET = "Wonder Boards"
HEADER_ROW = 4                 # 1-based row holding the column titles
FIRST_COUNT_COL = 6            # 0-based column of "Count @3p"
NO_CHAIN = "\u2014"            # the spreadsheet's em dash for "none"

SPECIAL_PREFIXES = {
    "Once per Age, build one card": "ONE_FREE_PER_AGE",
    "Immediately take one card from the discard": "PLAY_DISCARDED",
    "At the end of this Age, instead of discarding": "PLAY_LAST_CARD",
    "At the end of the game, choose one Guild": "COPY_GUILD",
}


def resource_name(word):
    """Convert a spreadsheet resource word ('Wood') to its wire form ('WOOD')."""
    name = word.strip().upper()
    if name not in RAW_MATERIALS + MANUFACTURED_GOODS:
        raise ValueError(f"unknown resource: {word!r}")
    return name


def parse_cost(text):
    """Parse 'Free', '1 coin' or '2 Clay, 1 Textile' into {coins, resources}."""
    cost = {"coins": 0, "resources": {}}
    if text.strip().lower() == "free":
        return cost
    for part in text.split(","):
        match = re.fullmatch(r"\s*(\d+)\s+(\w+)\s*", part)
        if not match:
            raise ValueError(f"bad cost: {text!r}")
        amount, word = int(match.group(1)), match.group(2)
        if word.lower() in ("coin", "coins"):
            cost["coins"] += amount
        else:
            cost["resources"][resource_name(word)] = amount
    return cost


def parse_scope(text):
    """Return the scopes ('LEFT', 'SELF', 'RIGHT') named in a 'board' phrase."""
    scope = []
    if "left neighbor" in text:
        scope.append("LEFT")
    if "own board" in text:
        scope.append("SELF")
    if "right neighbor" in text:
        scope.append("RIGHT")
    if not scope:
        raise ValueError(f"no scope in: {text!r}")
    return scope


def parse_subject(text):
    """Parse 'Grey card on your own board' into (what, colors, scope)."""
    subject, _, where = text.partition(" on ")
    scope = parse_scope(where)
    if subject.startswith("built Wonder stage"):
        return "STAGE", [], scope
    if subject.startswith("Military Defeat token"):
        return "DEFEAT", [], scope
    colors = [c.strip() for c in re.sub(r" cards?$", "", subject).split(",")]
    return "CARD", colors, scope


def per_count(coins, vp, subject):
    """Build a per_count effect: coins/VP for each matching item in scope."""
    what, colors, scope = parse_subject(subject)
    return {"type": "per_count", "what": what, "colors": colors,
            "scope": scope, "coins": coins, "vp": vp}


def parse_produce(piece):
    """Parse a 'Produces ...' piece into a produce effect."""
    multi = re.match(r"Produces (\d+) of: ([\w, ]+?)(?: \(choose.*\))?$", piece)
    if multi:
        amount = int(multi.group(1))
        options = [{resource_name(w): amount} for w in multi.group(2).split(",")]
        return {"type": "produce", "options": options, "sellable": True}
    single = re.fullmatch(r"Produces (\d+) (\w+)", piece)
    if single:
        options = [{resource_name(single.group(2)): int(single.group(1))}]
        return {"type": "produce", "options": options, "sellable": True}
    raise ValueError(f"bad produce: {piece!r}")


def parse_discount(piece):
    """Parse a 'Buy ... for 1 coin each' piece into a discount effect."""
    match = re.match(r"Buy ([\w, ]+?) from (.+?) for 1 coin each", piece)
    if not match:
        raise ValueError(f"bad discount: {piece!r}")
    resources = [resource_name(w) for w in match.group(1).split(",")]
    where = match.group(2)
    if "either" in where or ("left" in where and "right" in where):
        direction = "BOTH"
    else:
        direction = "LEFT" if "left" in where else "RIGHT"
    return {"type": "discount", "resources": resources, "direction": direction}


def parse_simple(piece):
    """Parse the fixed-format pieces (VP, coins, shields, science); else None."""
    for pattern, build in (
        (r"(\d+) Victory Points? \(fixed.*\)",
         lambda m: {"type": "vp", "amount": int(m.group(1))}),
        (r"Gain (\d+) coins immediately",
         lambda m: {"type": "coins", "amount": int(m.group(1))}),
        (r"(\d+) Military Shields?",
         lambda m: {"type": "shields", "amount": int(m.group(1))}),
        (r"Science symbol: player's choice.*",
         lambda m: {"type": "science", "symbol": "ANY"}),
        (r"Science symbol: (\w+)",
         lambda m: {"type": "science", "symbol": m.group(1).upper()}),
    ):
        match = re.fullmatch(pattern, piece)
        if match:
            return build(match)
    return None


def parse_gain_each(piece):
    """Parse 'Gain ... for each ...' pieces; return None if it is not one."""
    both = re.match(r"Gain (\d+) coins? and (\d+) Victory Points? for each (.+)$", piece)
    if both:
        return per_count(int(both.group(1)), int(both.group(2)), both.group(3))
    coins = re.match(r"Gain (\d+) coins? for each (.+)$", piece)
    if coins:
        return per_count(int(coins.group(1)), 0, coins.group(2))
    vp = re.match(r"Gain (\d+) Victory Points? for each (.+)$", piece)
    if vp:
        return per_count(0, int(vp.group(1)), vp.group(2))
    return None


def parse_piece(piece):
    """Parse one ';'-separated piece of an Effect string."""
    for prefix, name in SPECIAL_PREFIXES.items():
        if piece.startswith(prefix):
            return {"type": "special", "name": name}
    if piece.startswith("Produces"):
        return parse_produce(piece)
    if piece.startswith("Buy "):
        return parse_discount(piece)
    found = parse_simple(piece) or parse_gain_each(piece)
    if found is None:
        raise ValueError(f"unparsed effect piece: {piece!r}")
    return found


def parse_effects(text):
    """Parse a whole Effect cell into a list of effect dicts."""
    effects = []
    for piece in (p.strip() for p in text.split(";")):
        if not piece:
            continue
        if piece.startswith("(cannot be sold"):
            effects[-1]["sellable"] = False
        else:
            effects.append(parse_piece(piece))
    return effects


def parse_chain(text):
    """Parse a chain cell ('Stables, Dispensary' or an em dash) into a list."""
    text = (text or NO_CHAIN).strip()
    return [] if text == NO_CHAIN else [n.strip() for n in text.split(",")]


def card_record(row, age):
    """Build the card dict for one spreadsheet row."""
    name, color, cost, effect, chain_from, chain_to = row[:6]
    return {"name": name, "color": color, "ages": [age],
            "cost": parse_cost(cost), "effects": parse_effects(effect),
            "text": effect, "chain_from": parse_chain(chain_from),
            "chain_to": parse_chain(chain_to)}


def read_rows(sheet):
    """Yield data rows (those with a card name and a color) of a card sheet."""
    for row in sheet.iter_rows(min_row=HEADER_ROW + 1, values_only=True):
        if row[0] and row[1]:
            yield row


def merge_card(cards, record):
    """Add a card, merging the 'ages' of identical cards that repeat per Age."""
    old = cards.get(record["name"])
    if old is None:
        cards[record["name"]] = record
        return
    same = {k: v for k, v in old.items() if k != "ages"} == \
           {k: v for k, v in record.items() if k != "ages"}
    if not same:
        raise ValueError(f"{record['name']} differs between Ages")
    old["ages"] = sorted(set(old["ages"]) | set(record["ages"]))


def read_decks(workbook, cards):
    """Read the Age I-III sheets into decks (sheet order) and the card dict."""
    decks = {}
    for age, title in AGE_SHEETS.items():
        rows = []
        for row in read_rows(workbook[title]):
            merge_card(cards, card_record(row, age))
            counts = {str(p): int(row[FIRST_COUNT_COL + p - MIN_PLAYERS] or 0)
                      for p in range(MIN_PLAYERS, MAX_PLAYERS + 1)}
            rows.append({"card": row[0], "counts": counts})
        decks[str(age)] = rows
    return decks


def read_guilds(workbook, cards):
    """Read the guild sheet; return guild names in spreadsheet order."""
    names = []
    for row in workbook[GUILD_SHEET].iter_rows(min_row=HEADER_ROW + 1, values_only=True):
        if row[0] and row[1] == "Purple":
            record = card_record((row[0], row[1], row[2], row[3], None, None), 3)
            merge_card(cards, record)
            names.append(row[0])
    return names


def read_boards(workbook):
    """Read the Wonder Boards sheet into {board: {side: {start, stages}}}."""
    boards = {}
    for row in workbook[BOARD_SHEET].iter_rows(min_row=HEADER_ROW + 1, values_only=True):
        name, side, start, stage, cost, effect = row[:6]
        if not name:
            continue
        side_rec = boards.setdefault(name, {}).setdefault(
            side, {"start": resource_name(start), "stages": []})
        if int(stage) != len(side_rec["stages"]) + 1:
            raise ValueError(f"{name} {side}: stages out of order")
        side_rec["stages"].append({"cost": parse_cost(cost)["resources"],
                                   "effects": parse_effects(effect), "text": effect})
    return boards


def build(xlsx_path):
    """Convert the workbook at xlsx_path into the cards.json structure."""
    workbook = openpyxl.load_workbook(xlsx_path)
    cards = {}
    decks = read_decks(workbook, cards)
    guilds = read_guilds(workbook, cards)
    return {"cards": cards, "decks": decks, "guilds": guilds,
            "boards": read_boards(workbook)}


def main():
    """Write engine/cards.json from the workbook named on the command line."""
    if len(sys.argv) != 2:
        print("usage: python -m engine.make_cards Card_Database_7WD.xlsx")
        return 1
    data = build(sys.argv[1])
    with open(OUTPUT_PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1, ensure_ascii=False)
    print(f"wrote {OUTPUT_PATH}: {len(data['cards'])} cards, "
          f"{len(data['guilds'])} guilds, {len(data['boards'])} boards")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
