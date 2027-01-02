"""Plays one or both sides for simulate_doubles.js. Usage: doubles_policy.py <mode p1> <mode p2>; modes: decide, quick"""
import json, os, random, sys, pathlib; os.environ["CHAMPS_FORMAT"] = "doubles"; sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from champs.doubles import *; from champs.doubles_model import *; from champs.dex import SPECIES, ITEMS
import champs.doubles as D
D.W.update(json.loads(os.environ.get("DW", "{}"))); SC = float(os.environ.get("SC", ".12"))
md = load(); modes = sys.argv[1:3]; G = {}; rng = random.Random(5)
def mons(t):
    out = {}
    for m in t:
        st = next((s for s in SPECIES.values() if s["mega"] and s["stone"] == m["item"]), None); e = m["evs"]
        x = Mon(st["name"] if st else m["species"], m["item"], st["abilities"][0] if st else m["ability"], m["moves"], m["nature"] + ":" + "/".join(str(e[k]) for k in ("hp", "atk", "def", "spa", "spd", "spe")), .05); out[plain(x.name)] = x
    return out
def act(d):
    k = (d["g"], d["p"]); me = d["p"]; g = G.setdefault(k, dict(t=Tracker(), team=mons(d["team"]), pick=None))
    for ln in d["lines"]: g["t"].feed(ln)
    r = d.get("req")
    if not r or r.get("wait"): return None
    T = g["team"]
    if r.get("teamPreview"):
        names = list(T)
        if d.get("order"): o = d["order"]
        else:
            from champs.doubles_team import choose_four
            o = [names.index(plain(n)) + 1 for n in choose_four(list(T.values()), g["t"].s[1 - me]["preview"], rng)[0][1]] if modes[me] == "decide" else rng.sample(range(1, 7), 4)
            while sum(list(T.values())[i - 1].mega for i in o[:4]) > 1: o = rng.sample(range(1, 7), 4)
        g["pick"] = [names[i - 1] for i in o[:4]]; return "team " + "".join(map(str, o[:4]))
    side = r["side"]["pokemon"]; nm = [plain(species(Tracker.nm(p["details"]))["name"]) for p in side]; hp = {n: HPF(p["condition"]) for n, p in zip(nm, side)}
    S, pres = build(g["t"].view(), me, {n: T[n] for n in g["pick"]})
    S.bench[0] = [u for u in S.bench[0] if hp.get(plain(u.name), 0) > 0]
    for u in S.act[0]:
        if u: u.hp = max(hp[plain(u.name)], 0)
    slot = {n: i + 1 for i, n in enumerate(nm)}
    if r.get("forceSwitch"):
        out = []; used = set()
        for sl, f in enumerate(r["forceSwitch"]):
            if not f: out.append("pass"); continue
            S.act[0][sl] = None; S.bench[0] = [u for u in S.bench[0] if u.name not in used and not (slot[plain(u.name)] <= 2)]; i = best_in(S, 0)
            if i is None: out.append("pass"); continue
            used.add(S.bench[0][i].name); out.append(f"switch {slot[plain(S.bench[0][i].name)]}")
        return ", ".join(out)
    x = g["t"].s[1 - me]; prevs = [x["mons"][n]["prev"] if n else "entry" for n in x["act"]]
    if modes[me] == "decide": cands = [(o, m) for _, o, m in decide(S, md.predict(S, pres, prevs), switch_cost=SC, mega=any(q.get("canMegaEvo") for q in r["active"]), model=follow(md, S, pres))]
    else: cands = [(quick(S, 0, rng), 0) for _ in range(4)]
    def ok(o, m):
        out = []
        for sl, a in enumerate(o):
            A = r["active"][sl] if sl < len(r["active"]) else None
            if side[sl]["condition"].endswith("fnt"): out.append("pass"); continue
            if a is None: return None
            if a[0] == "switch":
                if A.get("trapped") or A.get("maybeTrapped") or slot[plain(a[1])] <= 2: return None
                out.append(f"switch {slot[plain(a[1])]}"); continue
            q = next((q for q in A["moves"] if q["id"] == tid(a[1]) and not q.get("disabled")), None)
            if not q: return None
            t = q.get("target") or (MOVES[tid(a[1])]["target"] if "pp" in q else None); ts = f" {a[2] + 1}" if t is None and a[2] in (0, 1) else "" if t not in ("normal", "any", "adjacentFoe", "adjacentAlly", "adjacentAllyOrSelf") else f" {a[2] + 1}" if a[2] in (0, 1) else f" -{2 - sl}" if a[2] == 2 or t == "adjacentAlly" else (f" -{sl + 1}" if t == "adjacentAllyOrSelf" else " 1")
            out.append(f"move {tid(a[1])}{ts}{' mega' if A.get('canMegaEvo') and m in (sl, None if modes[me] == 'quick' else sl) else ''}")
        return None if out[0].startswith("switch") and out[0] == out[1] else ", ".join(out)
    for o, m in cands:
        c = ok(o, m)
        if c: return c
    return "default"
for ln in sys.stdin:
    d = json.loads(ln)
    if d.get("end"): G.pop((d["g"], 0), 0); G.pop((d["g"], 1), 0); continue
    try: c = act(d); e = None
    except Exception as ex:
        import traceback; traceback.print_exc(limit=-4); c, e = "default", repr(ex)
    print(json.dumps(dict(c=c, e=e)), flush=True)
