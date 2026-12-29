"""STEP 1 - seed data. Run once per season/month.

Sources (both published for programmatic use):
  * usage stats: data.pkmn.cc, a normalised mirror of Smogon's monthly Showdown stats
  * replays:     replay.pokemonshowdown.com JSON API (turn-by-turn logs for the battle model)
"""
import http.client, json, os, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from .dex import DATA

STATS_URL = "https://data.pkmn.cc/stats/gen9championsbattlestadiumsingles.json"
REPLAY = "https://replay.pokemonshowdown.com"
UA = {"User-Agent": "champs-singles-seed/1.0 (personal, once per season)"}

def get(url, tries=6):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or k == tries - 1:
                raise
        except (urllib.error.URLError, http.client.HTTPException, OSError):      # dropped or cut-off connections too
            if k == tries - 1:
                raise
        time.sleep(3 * 2 ** k)

def download_stats(label, url=STATS_URL):
    raw = get(url)
    d = json.loads(raw)
    if len(d.get("pokemon", {})) < 50:
        raise RuntimeError("Stats file looks wrong or empty; keeping the previous one.")
    d["_meta"] = {"label": label, "url": url, "downloaded": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (DATA / "seasons").mkdir(parents=True, exist_ok=True)
    old = DATA / "stats.json"
    if old.exists() and json.loads(old.read_text(encoding="utf-8")).get("pokemon") == d["pokemon"]:
        print("NOTE: identical to the stats you already had - the new month is probably not published yet.")
    for p in (DATA / "seasons" / f"stats-{label}.json", old):
        p.write_text(json.dumps(d), encoding="utf-8")
    print(f"stats: {len(d['pokemon'])} Pokemon from {d['battles']:,} battles -> {old}")

class Pace:
    """at most one request per `gap` seconds, measured from start to start"""
    def __init__(self, gap): self.gap, self.last = gap, 0.0
    def get(self, url):
        time.sleep(max(0.0, self.last + self.gap - time.monotonic())); self.last = time.monotonic()
        return json.loads(get(url))

def download_replays(fmt, limit=1000, min_rating=0, delay=1.0):
    """Resumable: finished replays are skipped. Files hold only what the model needs (no player names)."""
    out = DATA / "replays"; out.mkdir(parents=True, exist_ok=True)
    before, seen, new = None, set(), 0; web = Pace(delay)
    while len(seen) < limit:
        q = {"format": fmt, **({"before": before} if before else {})}
        page = web.get(f"{REPLAY}/search.json?{urllib.parse.urlencode(q)}")
        for r in page:
            if len(seen) >= limit:
                break
            if r["id"] in seen:
                continue
            if min_rating and (r.get("rating") or 0) < min_rating:
                continue
            seen.add(r["id"])
            f = out / f"{r['id']}.json"
            if f.exists():
                continue
            d = web.get(f"{REPLAY}/{r['id']}.json")
            log = anonymise(d["log"])
            tmp = f.with_suffix(".part"); tmp.write_text(json.dumps({"id": r["id"], "time": r["uploadtime"], "rating": r.get("rating"), "log": log}), encoding="utf-8"); os.replace(tmp, f)
            new += 1
            if new % 50 == 0:
                print(f"  {new} new replays...", flush=True)
        if len(page) < 51 or page[-1]["uploadtime"] == before:
            break
        before = page[-1]["uploadtime"]
    print(f"replays: {new} new, {len(list(out.glob('*.json')))} total in {out}")

def anonymise(log):
    names, keep = {}, []
    for ln in log.split("\n"):
        p = ln.split("|")
        if len(p) > 3 and p[1] == "player" and p[3]:
            names[p[3]] = p[2]
            ln = f"|player|{p[2]}|{p[2]}"
        elif len(p) > 2 and p[1] == "win":
            ln = f"|win|{names.get(p[2], p[2])}"
        elif len(p) > 1 and p[1] in ("c", "c:", "j", "l", "J", "L", "raw", "inactive", "html", "uhtml", "n", "N", "chat"):
            continue
        keep.append(ln)
    return "\n".join(keep)
