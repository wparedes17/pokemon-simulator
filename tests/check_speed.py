"""How well do we predict who moves first? Real battles: only turns where both attack with the same priority.
python tests/check_speed.py [replays]        (the newest ones; default 1200)"""
import json, pathlib, sys
from collections import defaultdict
import numpy as np
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root))
from champs import battle_model as B, speed as V
from champs.dex import MOVES, SPECIES, tid, species
from champs.engine import priority
from champs.live import foe_mon
WX = {"SunnyDay": "Sun", "RainDance": "Rain", "Sandstorm": "Sand", "Snowscape": "Snow", "Snow": "Snow"}

def orders(log):
    """[(first, second)] with everything that changes Speed at that moment"""
    A = {}; wx = None; tr = False; tail = {}; turn = []; bad = False; out = []
    def close():
        if len(turn) == 2 and turn[0]["side"] != turn[1]["side"] and not bad: out.append(tuple(turn))
    for ln in log.split("\n"):
        q = ln.split("|")
        if len(q) < 2: continue
        k = q[1]; p = q[2][:2] if len(q) > 2 else ""
        if k == "turn": close(); turn = []; bad = False
        elif k in ("switch", "drag"):
            A[p] = dict(n=q[3].split(",")[0], b=0, st="", side=p); bad = True      # the order of a turn with a change says less: skip it
        elif k == "detailschange": A[p]["n"] = q[3].split(",")[0]
        elif k == "-weather": wx = WX.get(q[2])
        elif k in ("-fieldstart", "-fieldend") and "Trick Room" in ln: tr = k == "-fieldstart"
        elif k in ("-sidestart", "-sideend") and "Tailwind" in ln: tail[p] = k == "-sidestart"
        elif k in ("-boost", "-unboost") and p in A and q[3] == "spe": A[p]["b"] += int(q[4]) * (1 if k == "-boost" else -1)
        elif k in ("-clearallboost",): [a.update(b=0) for a in A.values()]
        elif k == "-status" and p in A: A[p]["st"] = q[3]
        elif k == "-curestatus" and p in A: A[p]["st"] = ""
        elif k == "move" and p in A and tid(q[3]) in MOVES:
            if len(turn) < 2: turn.append(dict(A[p], mv=tid(q[3]), wx=wx, tr=tr, tail=bool(tail.get(p)), forced="[from]" in ln))
        elif k == "cant": bad = True
    close(); return out

def run(n):
    fs = sorted((json.loads(f.read_text()) for f in (root / "data" / "replays").glob("*.json")), key=lambda d: d.get("time", 0))[-n:]; rows = []; game = []
    for g, d in enumerate(fs):
        E = defaultdict(list); seen = {}
        for a, b in orders(d["log"]):
            if any(tid(x["n"]) not in SPECIES for x in (a, b)): continue
            m = [foe_mon(x["n"]) for x in (a, b)]
            if priority(m[0], MOVES[a["mv"]]) != priority(m[1], MOVES[b["mv"]]) or "grassyglide" in (a["mv"], b["mv"]): continue
            if m[0].sp["name"] == m[1].sp["name"]: continue
            mod = [V.modifier(y, x["wx"], {"spe": max(-6, min(6, x["b"]))}, x["st"], x["tail"]) for x, y in zip((a, b), m)]; tr = a["tr"]; key = [(x["side"], species(x["n"])["base"]) for x in (a, b)]
            def chance(P0, P1):
                """P(the one that did move first moves first)"""
                v = [np.array([V.speed_of(x) * k for x, _ in P]) for P, k in ((P0, mod[0]), (P1, mod[1]))]; w = [np.array([p for _, p in P]) for P in (P0, P1)]
                c = ((v[0][:, None] > v[1]) + .5 * (v[0][:, None] == v[1])); r = float(w[0] @ c @ w[1]); return 1 - r if tr else r
            now = chance([(m[0], 1.)], [(m[1], 1.)]); prior = [V.posterior(y) for y in m]; post = [V.posterior(y, E[k]) for y, k in zip(m, key)]
            again = seen.get(tuple(key)) or seen.get(tuple(key[::-1])); rows.append((now, chance(*prior), chance(*post), bool(E[key[0]] or E[key[1]]), again is not None)); game.append(g); seen[tuple(key)] = 1
            for i, first in ((0, not tr), (1, tr)):                    # each one learns against the most likely Speed of the other
                o = 1 - i; best = post[o][0][0]; E[key[i]].append(V.evidence(m[i], (a, b)[i]["wx"], {"spe": (a, b)[i]["b"]}, (a, b)[i]["st"], (a, b)[i]["tail"], V.speed_of(best) * mod[o], first))
    return np.array(rows, float), np.array(game), len(fs)

if __name__ == "__main__":
    R, G, n = run(int(sys.argv[1]) if len(sys.argv) > 1 else 1200); c = lambda x: np.clip(x, .02, .98); print(f"{n} battles, {len(R)} turns where the order was a matter of Speed")
    for t, k in (("all", R[:, 3] >= 0), ("nothing learned yet", R[:, 3] == 0), ("after at least one order seen", R[:, 3] == 1), ("same two Pokemon again", R[:, 4] == 1)):
        r = R[k]; print(f"  {t:30s} n={len(r):5d}  right: " + ", ".join(f"{s} {100 * ((r[:, i] > .5).mean() + .5 * (r[:, i] == .5).mean()):.1f}%" for i, s in enumerate(("one assumed set", "usage only", "learned")))
                                   + "   log-loss: " + ", ".join(f"{-np.log(c(r[:, i])).mean():.3f}" for i in range(3)))
    k = R[:, 3] == 1; d = (R[:, 2] > .5) * 1. - (R[:, 0] > .5); u = np.unique(G[k]); S = np.array([[d[k & (G == g)].sum(), (k & (G == g)).sum()] for g in u]); z = np.random.default_rng(0).integers(len(S), size=(2000, len(S))); b = S[z].sum(1); lo, hi = np.percentile(100 * b[:, 0] / b[:, 1], [2.5, 97.5])
    print(f"  gain in right calls once an order was seen: {100 * d[k].mean():+.1f} points (95%: {lo:+.1f} to {hi:+.1f})")
