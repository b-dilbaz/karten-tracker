#!/usr/bin/env python3
"""Baut Kartenkataloge + Cardmarket-Preise für den Karten-Tracker.

Quellen:
  Pokémon:   TCGdex-Kartendatenbank (GitHub) für Karten, Sets und Cardmarket-Produkt-IDs,
             pokemon-tcg-data (GitHub) als zweite Bildquelle.
  One Piece: punk-records (GitHub, Daten von der offiziellen Bandai-Seite) für Karten und Bilder.
  Preise:    öffentlicher Cardmarket-Preisguide (Pokémon = Spiel 6, One Piece = Spiel 18).

Aufruf:
  python3 build.py <tcgdex-repo> <ausgabe-ordner> [--ptcg <pokemon-tcg-data>] [--op <punk-records>]

Preis pro Karte: Mittelwert-Median aus 7-Tage-Schnitt, 30-Tage-Schnitt und Trend.
Ein einzelner Ausreißer (zum Beispiel ein Fehlverkauf) zieht den Preis so nicht mehr hoch.
Zum Testen ohne Internet kann KT_PRICES auf einen Ordner mit price_guide_6.json,
price_guide_18.json und products_singles_18.json zeigen.
"""
import glob
import json
import os
import re
import statistics
import sys
import urllib.request

SERIES = {"Pedang & Perisai": "Sword & Shield", "その他": "Sonstige", "サン＆ムーン": "Sun & Moon", "ポケットモンスターカードゲーム": "Classic",
          "ポケモンカードe": "e-Card", "ポケモンカード★neo": "Neo", "ポケモンカードゲーム MEGA": "Mega", "Grund": "Grundset", "Miscellaneous": "Sonstige", "Trainer kits": "Trainer-Kits"}
CM = "https://downloads.s3.cardmarket.com/productCatalog/"
STR = r'"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\''


def fetch_json(rel):
    local = os.environ.get("KT_PRICES")
    if local:
        with open(os.path.join(local, os.path.basename(rel)), encoding="utf-8") as fh:
            return json.load(fh)
    req = urllib.request.Request(CM + rel, headers={"User-Agent": "karten-tracker"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def block(text, key, start=0):
    m = re.compile(r'(?m)^(?:\t| {1,4})["\']?' + re.escape(key) + r'["\']?\s*:\s*\{').search(text, start)
    if not m:
        return None
    i, depth = m.end(), 1
    while i < len(text) and depth:
        ch = text[i]
        if ch in "\"'":
            q = ch
            i += 1
            while i < len(text) and text[i] != q:
                i += 2 if text[i] == "\\" else 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return text[m.end():i - 1]


def strings(body):
    out = {}
    if not body:
        return out
    for m in re.finditer(r'["\']?([\w-]+)["\']?\s*:\s*(?:' + STR + ')', body):
        v = m.group(2) if m.group(2) is not None else m.group(3)
        out.setdefault(m.group(1), v.replace('\\"', '"').replace("\\'", "'"))
    return out


def scalar(text, key):
    m = re.search(r'(?m)^\s*' + re.escape(key) + r'\s*:\s*(?:' + STR + ')', text)
    return (m.group(1) if m.group(1) is not None else m.group(2)) if m else None


def pick(d, order):
    for k in order:
        if d.get(k):
            return d[k]
    return next(iter(d.values()), "")


# ---------- Preise ----------

def smooth(p, keys):
    vals = []
    for k in keys:
        v = p.get(k)
        if isinstance(v, (int, float)) and v > 0:
            vals.append(float(v))
    return round(statistics.median(vals), 2) if vals else None


def load_prices(game):
    data = fetch_json(f"priceGuide/price_guide_{game}.json")
    out = {}
    for p in data.get("priceGuides", []):
        out[p["idProduct"]] = (smooth(p, ["avg7", "avg30", "trend"]), smooth(p, ["avg7-holo", "avg30-holo", "trend-holo"]))
    return out, (data.get("createdAt") or "")[:10]


# ---------- Pokémon ----------

def base_cardmarket_id(ct):
    """Cardmarket-ID der normalen Version (ohne Stempel, ohne Sonderfolie)."""
    i = ct.find("variants")
    if i < 0:
        return None
    body = ct[i:]
    parts = re.split(r'\{\s*type\s*:', body)[1:]
    first = None
    for part in parts:
        m = re.search(r"cardmarket\s*:\s*(\d+)", part)
        if not m:
            continue
        cid = int(m.group(1))
        if first is None:
            first = cid
        if "stamp" not in part and "foil" not in part:
            return cid
    if first is None:
        m = re.search(r"cardmarket\s*:\s*(\d+)", body)
        first = int(m.group(1)) if m else None
    return first


SPECIES_URL = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/pokemon_species_names.csv"


def load_species():
    """Pokémon-Namen Japanisch/Englisch -> Deutsch (PokeAPI), damit man japanische Karten mit deutschem Namen findet."""
    try:
        src = os.environ.get("KT_SPECIES")
        if src:
            text = open(src, encoding="utf-8").read()
        else:
            with urllib.request.urlopen(urllib.request.Request(SPECIES_URL, headers={"User-Agent": "karten-tracker"}), timeout=60) as r:
                text = r.read().decode("utf-8")
    except Exception as e:  # noqa: BLE001
        print("Hinweis: Pokémon-Namensliste nicht geladen:", e)
        return None
    by_id = {}
    for line in text.splitlines()[1:]:
        parts = line.split(",")
        if len(parts) >= 3 and parts[1] in ("1", "6", "9", "11"):
            by_id.setdefault(parts[0], {})[parts[1]] = parts[2]
    ja, en = {}, {}
    for d in by_id.values():
        de = d.get("6")
        if not de:
            continue
        for k in ("1", "11"):
            if d.get(k):
                ja[d[k]] = de
        if d.get("9") and d["9"] != de:
            en[d["9"]] = de
    rx_ja = re.compile("|".join(re.escape(k) for k in sorted(ja, key=len, reverse=True)))
    rx_en = re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(en, key=len, reverse=True)) + r")\b")

    def tr(name):
        out = rx_ja.sub(lambda m: ja[m.group(0)] + " ", name)
        if out != name:
            out = out.replace("メガ", "Mega-")
            out = re.sub(r"(?<=[A-Za-z])(ex|EX|GX|VMAX|VSTAR)$", r" \1", out.strip())
        out = rx_en.sub(lambda m: en[m.group(0)], out)
        return re.sub(r"\s+", " ", out).strip()
    return tr


def load_ptcg(root):
    """Set-Liste von pokemon-tcg-data mit Bild-Vorlage pro Set."""
    if not root:
        return []
    sets = json.load(open(os.path.join(root, "sets", "en.json"), encoding="utf-8"))
    out = []
    for s in sets:
        f = os.path.join(root, "cards", "en", s["id"] + ".json")
        if not os.path.exists(f):
            continue
        tpl = None
        for c in json.load(open(f, encoding="utf-8"))[:5]:
            url, n = (c.get("images") or {}).get("small", ""), c.get("number", "")
            for a, b in ((f"/{n}.png", "/{n}.png"), (f"-{n}/small", "-{n}/small")):
                if n and url.endswith(a):
                    tpl = url[: -len(a)] + b
                    break
            if tpl:
                break
        if tpl:
            out.append({"code": (s.get("ptcgoCode") or "").upper(), "name": re.sub(r"\W+", "", s["name"].lower()),
                        "date": s.get("releaseDate", "").replace("/", "-"), "total": s.get("printedTotal") or s.get("total"), "tpl": tpl})
    return out


def match_ptcg(ptcg, code, en_name, date, official):
    nm = re.sub(r"\W+", "", (en_name or "").lower())
    cands = [p for p in ptcg if code and p["code"] == code.upper()]
    if len(cands) > 1:
        cands = [p for p in cands if p["total"] == official] or [p for p in cands if p["name"] == nm] or cands[:1]
    if not cands:
        cands = [p for p in ptcg if p["name"] == nm and p["date"][:7] == (date or "")[:7]]
    return cands[0]["tpl"] if len(cands) == 1 else None


def build_pokemon(root, name_order, set_name_order, prices, ptcg, tr=None):
    sets = []
    for serie_file in sorted(glob.glob(os.path.join(root, "*.ts"))):
        serie_dir = serie_file[:-3]
        stxt = open(serie_file, encoding="utf-8").read()
        serie_name = pick(strings(block(stxt, "name")), set_name_order)
        serie_name = SERIES.get(serie_name, serie_name)
        serie_id = scalar(stxt, "id") or ""
        if "pocket" in serie_name.lower() or "pocket" in os.path.basename(serie_dir).lower():
            continue
        for set_file in sorted(glob.glob(os.path.join(serie_dir, "*.ts"))):
            t = open(set_file, encoding="utf-8").read()
            sid = scalar(t, "id")
            card_dir = set_file[:-3]
            if not sid or not os.path.isdir(card_dir):
                continue
            rd = scalar(t, "releaseDate") or pick(strings(block(t, "releaseDate")), ["ja", "zh-tw", "ko", "en"])
            cc = block(t, "cardCount") or ""
            mo = re.search(r"official\s*:\s*(\d+)", cc)
            ab = strings(block(t, "abbreviations"))
            names = strings(block(t, "name"))
            cards = []
            for cf in glob.glob(os.path.join(card_dir, "*.ts")):
                ct = open(cf, encoding="utf-8").read()
                lid = os.path.basename(cf)[:-3]
                nm = pick(strings(block(ct, "name")), name_order)
                if tr:
                    nm = tr(nm)
                cid = base_cardmarket_id(ct)
                v = vr = None
                if cid in prices:
                    v, vr = prices[cid]
                row = [lid, nm]
                if v is not None or vr is not None:
                    row += [v, vr] if vr is not None else [v]
                cards.append(row)
            if not cards:
                continue
            cards.sort(key=lambda r: (int(re.sub(r"\D", "", r[0]) or 0), r[0]))
            official = int(mo.group(1)) if mo else 0
            s = {"id": sid, "n": pick(names, set_name_order), "s": serie_name, "sr": serie_id,
                 "d": rd or "", "o": official, "a": ab.get("official", ""), "c": cards}
            tpl = match_ptcg(ptcg, ab.get("official", ""), names.get("en"), rd, official) if ptcg else None
            if tpl:
                s["pi"] = tpl
            sets.append(s)
    sets.sort(key=lambda s: s["d"] or "0000", reverse=True)
    return sets


# ---------- One Piece ----------

OP_GROUPS = [("OP", "Booster"), ("EB", "Extra Booster"), ("PRB", "Premium Booster"), ("ST", "Starter Deck")]
CODE_RE = re.compile(r"\(((?:P|OP\d{2}|ST\d{2}|EB\d{2}|PRB\d{2})-\d{3})\)\s*$")
VER_RE = re.compile(r"\(V\.?\s*(\d+)\)", re.I)


def op_cardmarket_map():
    """Kartennummer + Version -> Cardmarket-Produkt-ID (One Piece)."""
    prods = fetch_json("productList/products_singles_18.json").get("products", [])
    by_code = {}
    for p in prods:
        m = CODE_RE.search(p.get("name", ""))
        if m:
            by_code.setdefault(m.group(1), []).append(p)
    # Haupt-Erweiterung pro Set-Kürzel = die Erweiterung mit den meisten Karten dieses Kürzels
    count = {}
    for code, ps in by_code.items():
        pre = code.split("-")[0]
        for p in ps:
            count.setdefault(pre, {}).setdefault(p["idExpansion"], 0)
            count[pre][p["idExpansion"]] += 1
    main = {pre: max(c, key=c.get) for pre, c in count.items()}

    def order(p):
        v = VER_RE.search(p.get("name", ""))
        return (int(v.group(1)) if v else 0, p["idProduct"])

    out = {}
    for code, ps in by_code.items():
        home = sorted([p for p in ps if p["idExpansion"] == main[code.split("-")[0]]], key=order)
        other = sorted([p for p in ps if p["idExpansion"] != main[code.split("-")[0]]], key=order)
        out[code] = (home, other)
    return out


def op_product(cm, cid):
    base, _, suf = cid.partition("_")
    home, other = cm.get(base, ([], []))
    if not suf:
        return home[0]["idProduct"] if home else None
    m = re.match(r"([pr])(\d+)", suf)
    if not m:
        return None
    n = int(m.group(2))
    if m.group(1) == "p":
        return home[n]["idProduct"] if len(home) > n else None
    return other[n - 1]["idProduct"] if len(other) >= n else None


def build_onepiece(root, prices, cm):
    """Ein Set pro Kürzel auf der Karte (OP17, EB04, ST01, P = Promo)."""
    cards, titles = {}, {}
    for lang in ("japanese", "english"):  # Englisch zuletzt, damit englische Namen gewinnen
        idx = os.path.join(root, lang, "index", "cards_by_id.json")
        if not os.path.exists(idx):
            continue
        for cid, c in json.load(open(idx, encoding="utf-8")).items():
            cards[cid] = c
        for v in json.load(open(os.path.join(root, lang, "packs.json"), encoding="utf-8")).values():
            codes = list(dict.fromkeys(a + b for a, b in re.findall(r"(OP|EB|PRB|ST)-?(\d{2})", v.get("raw_title", ""))))
            title = (v.get("title_parts") or {}).get("title") or v.get("raw_title", "")
            title = re.sub(r"【.*?】|\[.*?\]|^(ブースターパック|エクストラブースター|プレミアムブースター|スタートデッキ)\s*", "", title).strip()
            for i, code in enumerate(codes):
                # Englischer Name gewinnt für das erste Kürzel im Paketnamen
                if lang == "english" and i == 0:
                    titles[code] = title
                else:
                    titles.setdefault(code, title)
    groups = {}
    for cid in cards:
        groups.setdefault(cid.split("-")[0], []).append(cid)
    sets = []
    for code, ids in groups.items():
        grp = next((g for pre, g in OP_GROUPS if re.fullmatch(pre + r"\d+", code)), "Promo")
        rows = []
        for cid in sorted(ids, key=lambda x: (x.split("_")[0], len(x), x)):
            row = [cid, cards[cid].get("name") or cid]
            prod = op_product(cm, cid) if cm else None
            if prod in prices and prices[prod][0] is not None:
                row.append(prices[prod][0])
            rows.append(row)
        num = int(re.sub(r"\D", "", code) or 0)
        sets.append({"id": code, "n": titles.get(code, "Promo-Karten" if code == "P" else code), "s": grp, "sr": "",
                     "d": "", "o": sum(1 for r in rows if "_" not in r[0]), "a": code, "c": rows,
                     "_k": ([g for _, g in OP_GROUPS] + ["Promo"]).index(grp) * 1000 - num})
    sets.sort(key=lambda s: s.pop("_k"))
    return sets


def main():
    args = sys.argv[1:]
    opt = {}
    for flag in ("--ptcg", "--op"):
        if flag in args:
            i = args.index(flag)
            opt[flag] = args[i + 1]
            del args[i:i + 2]
    repo, out = args[0], args[1]
    os.makedirs(out, exist_ok=True)
    prices, pdate = load_prices(6)
    ptcg = load_ptcg(opt.get("--ptcg"))
    cats = {
        "intl": build_pokemon(os.path.join(repo, "data"), ["de", "en", "fr", "es", "it"], ["de", "en", "fr"], prices, ptcg),
        "asia": build_pokemon(os.path.join(repo, "data-asia"), ["en", "id", "ja", "zh-tw", "ko", "zh-cn"], ["en", "id", "ja", "zh-tw", "ko"], prices, [], load_species()),
    }
    if opt.get("--op"):
        op_prices, op_date = load_prices(18)
        cats["op"] = build_onepiece(opt["--op"], op_prices, op_cardmarket_map())
    for k, sets in cats.items():
        with open(os.path.join(out, f"catalog-{k}.json"), "w", encoding="utf-8") as fh:
            json.dump({"u": pdate if k != "op" else op_date, "sets": sets}, fh, ensure_ascii=False, separators=(",", ":"))
        n = sum(len(s["c"]) for s in sets)
        np = sum(1 for s in sets for c in s["c"] if len(c) > 2)
        pi = sum(1 for s in sets if s.get("pi"))
        print(f"{k}: {len(sets)} Sets, {n} Karten, {np} mit Preis" + (f", {pi} Sets mit zweiter Bildquelle" if k == "intl" else ""))


if __name__ == "__main__":
    main()
