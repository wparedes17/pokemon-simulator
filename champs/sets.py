"""Turn usage marginals into coherent sets.

The source gives P(move), P(item), P(nature+spread) separately, so a real set has to be inferred: we score
combinations by their marginals and reject incoherent ones (attack stat not used, status moves on Choice items...).
"""
import json
from functools import lru_cache
from itertools import combinations
from math import log
from .dex import DATA, ITEMS, MOVES, SPECIES, NATURES, tid
from .engine import Mon, UNRELIABLE

@lru_cache(maxsize=1)
def stats():
    p = DATA / "stats.json"
    if not p.exists(): raise SystemExit("No data/stats.json. Run: python -m champs download")
    return json.loads(p.read_text(encoding="utf-8"))

SEEN = None           # {pokemon: {"n": appearances, "items": {item: times it showed}}}, learned from replays
SHOWS = {"leftovers", "toxicorb", "flameorb", "airballoon", "lifeorb"}         # items that always show themselves

HIDDEN = None         # {pokemon: {item: share}} for items newer than the usage stats, estimated from damage (hidden.py)

def set_hidden(d):
    global HIDDEN
    HIDDEN = d or {}; infer_sets.cache_clear(); item_odds.cache_clear()

def set_seen(d):
    global SEEN
    SEEN = d; infer_sets.cache_clear(); item_odds.cache_clear()

@lru_cache(maxsize=None)
def item_odds(name):
    """{item: P(it holds it)}: what replays showed, the usage stats for the part that stays hidden, and the newest items, which those stats do not list"""
    global HIDDEN
    if HIDDEN is None: p = DATA / "hidden_items.json"; HIDDEN = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    d = _known_odds(name); new = {i: p for i, p in HIDDEN.get(name, {}).items() if i not in stats()["pokemon"].get(name, {}).get("items", {})}
    if not new: return d
    left = max(0., 1 - sum(new.values())); out = {**{i: p * left for i, p in d.items() if i not in new}, **new}; return dict(sorted(out.items(), key=lambda q: -q[1]))

def _known_odds(name):
    global SEEN
    if SEEN is None: p = DATA / "seen_items.json"; SEEN = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    st = stats()["pokemon"].get(name, {}).get("items", {}); z = SEEN.get(name)
    if not z or z["n"] < 10: return dict(st)
    r = {i: c / z["n"] for i, c in z["items"].items() if tid(i) in ITEMS and not ITEMS[tid(i)]["mega"]}; left = max(0, 1 - sum(r.values()))
    h = {i: p for i, p in st.items() if tid(i) not in SHOWS}; t = sum(h.values()); out = dict(r)
    for i, p in h.items(): out[i] = out.get(i, 0) + left * p / t
    return dict(sorted(out.items(), key=lambda q: -q[1]))

def usage(): return {n: e["usage"]["weighted"] for n, e in stats()["pokemon"].items()}

SETUP_P = {"swordsdance", "dragondance", "bulkup", "honeclaws", "curse", "bellydrum", "howl", "coil", "victorydance"}
SETUP_S = {"nastyplot", "calmmind", "tailglow", "quiverdance", "takeheart"}

def _coherence(sp, item, spread, moves):
    """log-penalty for combinations that make no sense together"""
    nat, p = spread.split(":"); hp, atk, df, spa, spd, spe = map(int, p.split("/")); up, dn = NATURES[nat]
    ms = [MOVES[tid(m)] for m in moves]; ids = {tid(m) for m in moves}
    ph = [m for m in ms if m["cat"] == "Physical" and not m["offStat"] and not m["offFrom"]]; sc = [m for m in ms if m["cat"] == "Special"]
    stt = [m for m in ms if m["cat"] == "Status"]; it = tid(item); s = 0.0
    if not ph and not sc and not any(m["cat"] != "Status" for m in ms): s -= 3
    invP, invS = atk + (10 if up == "atk" else 0), spa + (10 if up == "spa" else 0)
    if invP >= 20 and not ph: s -= 6
    if invS >= 20 and not sc: s -= 6
    if invP >= 20 and invS < 10: s -= 1.2 * len(sc)
    if invS >= 20 and invP < 10: s -= 1.2 * len([m for m in ph if m["pri"] <= 0])
    if dn == "atk": s -= 1.5 * len(ph)
    if dn == "spa": s -= 1.5 * len(sc)
    if ids & SETUP_P and not ph or ids & SETUP_S and not sc: s -= 6
    if ids & SETUP_P and dn == "atk" or ids & SETUP_S and dn == "spa": s -= 4
    if len(ids & (SETUP_P | SETUP_S)) > 1: s -= 2
    if it.startswith("choice"): s -= 5 * len([m for m in stt if m["name"] not in ("Trick", "Switcheroo")])
    if it == "choiceband" and sc or it == "choicespecs" and ph: s -= 3
    if it == "assaultvest": s -= 8 * len(stt)
    if it == "choicescarf" and spe < 10: s -= 3
    if it in ("leftovers", "rockyhelmet") and hp < 10: s -= 1
    if it == "focussash" and hp > 20: s -= 1.5
    ty = [m["type"] for m in ph + sc if m["bp"] >= 50]
    s -= .8 * (len(ty) - len(set(ty)))                                  # redundant coverage
    if ty and not set(ty) & set(sp["types"]): s -= 1
    if ids & {"sleeptalk"} and "rest" not in ids: s -= 6
    return s

@lru_cache(maxsize=None)
def infer_sets(name, k=2):
    """k most plausible, mutually different sets for one Pokemon"""
    e = stats()["pokemon"][name]; sp = SPECIES[tid(name)]; top = lambda d, n: [(a, p) for a, p in sorted(d.items(), key=lambda q: -q[1]) if a != "Nothing"][:n]
    lg = lambda p: log(max(min(p, .97), 1e-4))
    items = [(sp["stone"], 1.0)] if sp["mega"] and sp["stone"] else [q for q in top(item_odds(name), 8) if not ITEMS[tid(q[0])]["mega"]][:5]
    spreads = top(e["spreads"], 8); mv = [q for q in top(e["moves"], 11) if tid(q[0]) in MOVES]
    ability = sp["abilities"][0] if sp["mega"] else (top(e["abilities"], 1) or [(sp["abilities"][0], 1)])[0][0]
    mvsets = [(ms, sum(lg(p) - lg(1 - p) for _, p in ms)) for ms in combinations(mv, min(4, len(mv)))]
    cand = []
    for it, pi in items or [("", 1)]:
        for sr, ps in spreads:
            for ms, sm in mvsets:
                names = tuple(m for m, _ in ms)
                cand.append((.8 * sm + lg(pi) + .6 * lg(ps) + _coherence(sp, it, sr, names), it, sr, names))
    cand.sort(key=lambda q: -q[0]); out = []
    for sc, it, sr, names in cand:
        if all(it != o.item or len(set(names) & set(o.moves)) <= 2 for o in out):
            out.append(Mon(name, it, ability, names, sr, e["usage"]["weighted"]))
        if len(out) == k: break
    return tuple(out)

def load_pool(top=60, sets=1):
    u = usage(); names = sorted(u, key=lambda n: -u[n])[:top]
    return [s for n in names for s in infer_sets(n, sets)[:sets]]
