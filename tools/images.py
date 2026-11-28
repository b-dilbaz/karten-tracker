"""Eigene Bildablage für Karten, die bei den freien Bildquellen fehlen.

Läuft in der GitHub Action nach build.py:
  python3 tools/images.py data img --op /tmp/punk

Für jede One-Piece-Karte wird geprüft, ob Limitless oder optcgapi ein Bild hat.
Fehlt es dort, wird das offizielle Bild (Bandai, über punk-records) geladen,
verkleinert und als img/op/<ID>.webp ins Repo gelegt. Die App nimmt dann
zuerst dieses Bild. Die Liste der eigenen Bilder steht in catalog-op.json unter "li".
"""
import io
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LIM = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/one-piece/"
OPTCG = "https://optcgapi.com/media/static/Card_Images/"
UA = {"User-Agent": "Mozilla/5.0 (karten-tracker)"}
MAX_NEW = int(os.environ.get("KT_MAX_IMG", "800"))  # pro Lauf, damit die Action nicht ewig läuft
WIDTH = 450


def status(url, method="HEAD"):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA, method=method), timeout=30) as r:
            return r.status, r.headers.get("Content-Type", "")
    except Exception:  # noqa: BLE001
        return 0, ""


def has_extern(cid, jp=False):
    pre = cid.split("-")[0]
    urls = [LIM + pre + "/" + cid + "_JP.webp"] if jp else [LIM + pre + "/" + cid + "_EN.webp", LIM + pre + "/" + cid + "_JP.webp", OPTCG + cid + ".jpg"]
    for u in urls:
        code, ct = status(u)
        if code == 200 and ct.startswith("image"):
            return True
    return False


def download(urls, dest):
    from PIL import Image
    for u in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60) as r:
                if r.status != 200 or not r.headers.get("Content-Type", "").startswith("image"):
                    continue
                im = Image.open(io.BytesIO(r.read())).convert("RGB")
        except Exception:  # noqa: BLE001
            continue
        try:
            if im.width > WIDTH:
                im = im.resize((WIDTH, round(im.height * WIDTH / im.width)), Image.LANCZOS)
            im.save(dest + ".tmp", "WEBP", quality=82, method=6)
            os.replace(dest + ".tmp", dest)
        except Exception:  # noqa: BLE001
            continue
        return True
    return False


def main():
    args = sys.argv[1:]
    if len(args) < 4 or args[2] != "--op":
        print("Aufruf: images.py <data-ordner> <img-ordner> --op <punk-records>")
        sys.exit(1)
    data, img, punk = args[0], args[1], args[3]
    cat_file = os.path.join(data, "catalog-op.json")
    cat = json.load(open(cat_file, encoding="utf-8"))
    out_dir = os.path.join(img, "op")
    os.makedirs(out_dir, exist_ok=True)

    # offizielle Bild-Adressen, japanisch zuerst (die Seite lädt vom Server aus zuverlässig)
    official = {}
    for lang in ("japanese", "english", "english-asia"):
        f = os.path.join(punk, lang, "index", "cards_by_id.json")
        if os.path.exists(f):
            for cid, c in json.load(open(f, encoding="utf-8")).items():
                if c.get("img_url"):
                    official.setdefault(cid, []).append(c["img_url"])

    ext_file = os.path.join(out_dir, "extern.json")
    extern = set(json.load(open(ext_file))) if os.path.exists(ext_file) else set()
    local = {f[:-5] for f in os.listdir(out_dir) if f.endswith(".webp")}

    # Versionen nur aus Japan (japanischer Name) haben eine eigene Zählung, dort zählen nur japanische Bilder
    jp_ids = {c[0] for s in cat["sets"] for c in s["c"] if re.search("[\u3040-\u30ff\u4e00-\u9fff]", c[1] or "")}
    extern -= jp_ids  # früher auch mit englischem Bild akzeptiert, deshalb neu prüfen
    ids = sorted({c[0] for s in cat["sets"] for c in s["c"] if "_r" not in c[0]})
    todo = [i for i in ids if i not in local and i not in extern]
    print("One Piece Bilder:", len(ids), "Karten,", len(local), "eigene,", len(extern), "extern bekannt,", len(todo), "zu prüfen")

    with ThreadPoolExecutor(16) as ex:
        ok = list(ex.map(lambda i: has_extern(i, i in jp_ids), todo))
    missing = [i for i, o in zip(todo, ok) if not o]
    extern |= {i for i, o in zip(todo, ok) if o}

    def get(cid):
        return cid if download(official.get(cid, []), os.path.join(out_dir, cid + ".webp")) else None

    with ThreadPoolExecutor(8) as ex:
        got = [g for g in ex.map(get, missing[:MAX_NEW]) if g]
    local |= set(got)
    failed = [i for i in missing[:MAX_NEW] if i not in got]
    print("Neu geladen:", len(got), "| ohne Bild:", len(failed), failed[:40])

    json.dump(sorted(extern), open(ext_file, "w"), separators=(",", ":"))
    cat["li"] = sorted(local)
    json.dump(cat, open(cat_file, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
