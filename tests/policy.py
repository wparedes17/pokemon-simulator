"""Decision server for simulate_policy.js: one JSON state per line in, one choice out."""
import json, sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from champs import battle_model as B; from champs.live import decide, send_in, choose_three, plain, foe_form
from champs.engine import Mon; from champs.dex import species, SPECIES, tid
md = B.load(); mode = sys.argv[1]; teams = {}
def mons(t):
    out = []
    for m in t:
        n = m["species"]; st = next((s for s in SPECIES.values() if s["mega"] and s["stone"] == m["item"]), None); e = m["evs"]
        out.append(Mon(st["name"] if st else n, m["item"], st["abilities"][0] if st else m["ability"], m["moves"], m["nature"] + ":" + "/".join(str(e[k]) for k in ("hp", "atk", "def", "spa", "spd", "spe")), .05))
    return out
for ln in sys.stdin:
    d = json.loads(ln)
    try:
        if d["t"] == "preview":
            T = mons(d["team"]); teams[d["g"]] = T; best = choose_three(T, [plain(x) for x in d["opp"]]); names = [m.name for m in T]; tr = best[0][1]
            r = dict(order=[names.index(n) + 1 for n in tr])
        else:
            T = {m.base: m for m in teams[d["g"]]}; nm = lambda x: T[species(x)["base"]].name; S = d["S"]
            S["sets"] = {T[species(n)["base"]].name: T[species(n)["base"]] for n in S["me"]}; S["me"] = {nm(n): h for n, h in S["me"].items()}; S["st_me"] = {nm(n): h for n, h in S["st_me"].items()}; S["active"] = nm(S["active"])
            f = {}; 
            for n, x in S["foe"].items(): f[plain(n)] = dict(hp=x["hp"], rev=set(x["rev"]), mega=x["mega"])
            S["foe"] = f; S["foe_active"] = plain(S["foe_active"]); S["st_foe"] = {plain(k): v for k, v in S["st_foe"].items()}
            seen = {species(n)["base"] for n in f}; S["unseen"] = [plain(o) for o in d["opp"] if species(o)["base"] not in seen] if len(f) < 3 else []
            if d["t"] == "send": r = dict(switch=species(send_in(S)[0][1])["base"])
            else:
                if mode == "old":
                    F = S["foe"][S["foe_active"]]; fm = foe_form(S["foe_active"], F["mega"]); b = {foe_form(n, x["mega"]): 1. for n, x in f.items() if n != S["foe_active"] and x["hp"] > 0}
                    pr, *_ = md.predict(fm, S["active"], 100 * F["hp"], 100 * S["me"][S["active"]], S["prev"], F["rev"], (), b, None, S["last"])
                    res = B.advise(S["sets"][S["active"]], pr, fm, 100 * S["me"][S["active"]], 100 * F["hp"], [(S["sets"][n], 100 * h) for n, h in S["me"].items() if n != S["active"]])
                else: res, *_ = decide(S, md)
                r = dict(rank=[[k, species(w)["base"] if k == "switch" else tid(w)] for _, k, w in res])
    except Exception as e:
        import traceback; traceback.print_exc(); r = dict(error=repr(e))
    print(json.dumps(r), flush=True)
