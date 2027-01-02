"""How often a Pokemon holds an item that never shows itself and that the usage stats do not know yet.

The usage stats are published once a month. When a new ruleset adds items (Choice Band, Choice Specs and Assault Vest on 2 December 2026) they say 0%
for a whole month. Replays do not name these items either, but they show the damage: every hit is compared with what the usual sets do, and
with the same sets holding the new item. The share of each Pokemon that holds it is the one that explains all its hits best (EM), pulled towards the
share of all Pokemon while there is little to go on.
"""
import re
from collections import defaultdict
import numpy as np
from .dex import MOVES, NATURES, SPECIES, species, tid
from .engine import Mon, damage

NEW = {"Choice Band": ("does", "Physical", 1.5), "Choice Specs": ("does", "Special", 1.5), "Assault Vest": ("takes", "Special", 1.5)}
NOISE, FAT = .06, .04           # roll of 85-100% as a normal error of the logarithm; share of hits that something else explains
MIN = 8                         # fewer appearances than this say nothing about one Pokemon

def _hp(x):
    x = x.split(" ")[0]
    if x.startswith("0"): return 0.
    a, _, b = x.partition("/"); return float(a) / float(b.rstrip("gyr") or 100)

def hits(log):
    """clean hits of one battle -> [(side, attacker, defender, move, HP before, after, attacker HP, stages, burned, weather)], {(side, name): choice still possible}, {(side, name): used a status move}, {(side, name): items seen}"""
    S = {p: dict(act=None, hp=1., b={}, st="", scr=set(), sub=False, stay=None) for p in ("p1", "p2")}; hp = {}; out = []; free = defaultdict(lambda: True); status = defaultdict(bool); items = defaultdict(set); wx = None; mv = None; crit = odd = False
    nm = lambda t: (lambda n: SPECIES.get(tid(n), {}).get("battleOnly") or n)(t.split(",")[0].replace("-*", ""))
    for ln in log.split("\n"):
        q = ln.split("|"); k = q[1] if len(q) > 1 else ""
        if k == "-weather": wx = {"SunnyDay": "Sun", "RainDance": "Rain", "Sandstorm": "Sand", "Snowscape": "Snow", "Snow": "Snow"}.get(q[2]); continue
        if len(q) < 3 or q[2][:2] not in S:
            if k in ("turn", "upkeep"): mv = None
            continue
        p = q[2][:2]; s = S[p]
        if k in ("switch", "drag"): s.update(act=nm(q[3]), b={}, sub=False, stay=None); s["hp"] = _hp(q[4]); s["st"] = (q[4].split(" ") + [""])[1]; mv = None
        elif k == "detailschange": s["act"] = nm(q[3])
        elif k == "move":
            m = tid(q[3]); mv = None
            if m not in MOVES or "[from]" in ln: continue
            if MOVES[m]["cat"] == "Status": status[p, s["act"]] = True
            if s["stay"] not in (None, m): free[p, s["act"]] = False
            s["stay"] = m; mv = (p, m); crit = odd = False
        elif k == "-crit": crit = True
        elif k in ("-activate", "-immune", "-miss", "-hitcount", "-enditem") and mv and p != mv[0]: odd = True
        elif k == "-damage":
            h = _hp(q[3]); o = "p2" if p == "p1" else "p1"; a = S[o]
            if mv and mv[0] == o and "[from]" not in ln and not odd and not s["sub"] and a["act"] and s["act"] and .02 < h < s["hp"]:
                m = MOVES[mv[1]]; b = {**a["b"], **{"d_" + z: v for z, v in s["b"].items()}, **({"d_rf": 5} if "rf" in s["scr"] else {}), **({"d_ls": 5} if "ls" in s["scr"] else {})}
                out.append((o, a["act"], s["act"], m["name"], s["hp"], h, a["hp"], b, a["st"] == "brn", wx, crit))
            s["hp"] = h; mv = mv if "[from]" in ln else None
        elif k in ("-heal", "-sethp"): s["hp"] = _hp(q[3])
        elif k in ("-boost", "-unboost"): s["b"][q[3]] = max(-6, min(6, s["b"].get(q[3], 0) + int(q[4]) * (1 if k == "-boost" else -1)))
        elif k == "-setboost": s["b"][q[3]] = int(q[4])
        elif k in ("-clearboost", "-clearnegativeboost"): s["b"] = {}
        elif k == "-status": s["st"] = q[3]
        elif k == "-curestatus": s["st"] = ""
        elif k in ("-start", "-end") and "Substitute" in ln: s["sub"] = k == "-start"
        elif k in ("-sidestart", "-sideend"):
            for w, z in (("Reflect", "rf"), ("Light Screen", "ls"), ("Aurora Veil", "rf"), ("Aurora Veil", "ls")):
                if w in ln: (s["scr"].add if k == "-sidestart" else s["scr"].discard)(z)
        r = re.search(r"\[from\] item: ([^|]+)", ln)
        if r:
            of = re.search(r"\[of\] (p[12])", ln); w = of[1] if of and k == "-damage" else p; items[w, S[w]["act"]].add(r[1])
        elif k in ("-item", "-enditem") and "Trick" not in ln and "Switcheroo" not in ln: items[p, s["act"]].add(q[3])
        elif k == "-activate" and "Poltergeist" in ln: items[p, s["act"]].add(q[-1])
    return out, free, status, items

def collect(logs):
    """{new item: {name: [(likelihood without it, with it), ...]}}, one pair per Pokemon and battle"""
    from .battle_model import profile
    from .sets import stats
    U = stats()["pokemon"]; ev = {i: defaultdict(list) for i in NEW}; cache = {}
    def spreads(n, stat, bulk):
        if (n, stat, bulk) not in cache:
            m = profile(n)[0]; sp = sorted(U.get(m.name, {}).get("spreads", {m.spread: 1.}).items(), key=lambda z: -z[1])[:12]; t = sum(w for _, w in sp); L = []
            for x, w in sp: z = Mon(m.name, "", m.ability, (), x).stats; L.append((np.log(z[stat] * (z["hp"] if bulk else 1)), w / t))
            z = Mon(m.name, "", m.ability, (), m.spread); cache[n, stat, bulk] = (z, np.array([a for a, _ in L]) - np.log(z.stats[stat] * (z.stats["hp"] if bulk else 1)), np.array([w for _, w in L]))
        return cache[n, stat, bulk]
    def boost(n, m):
        """{multiplier: chance} from the items the usage stats know"""
        if (n, m["name"]) not in cache:
            from .dex import ITEMS
            r = defaultdict(float); it = U.get(species(n)["name"], {}).get("items", {})
            for i, w in it.items(): j = ITEMS.get(tid(i), {}); r[1.3 if tid(i) == "lifeorb" else 1.2 if j.get("boost") == m["type"] else 1.1 if tid(i) == ("muscleband" if m["cat"] == "Physical" else "wiseglasses") else 1.] += w
            t = sum(r.values()); cache[n, m["name"]] = {k: v / t for k, v in r.items()} if t else {1.: 1.}
        return cache[n, m["name"]]
    for log in logs:
        try: H, free, status, items = hits(log)
        except (IndexError, KeyError, ValueError): continue
        G = defaultdict(list)
        for p, a, d, mv, h0, h1, ha, b, burn, wx, crit in H:
            m = MOVES[tid(mv)]
            if any(tid(x) not in SPECIES for x in (a, d)) or m["multihit"] or m["damage"] or m["offFrom"] or m["name"] in ("Triple Axel", "Super Fang", "Ruination", "Nature's Madness", "Knock Off", "Last Respects", "Rage Fist", "Hex", "Infernal Parade", "Acrobatics", "Foul Play", "Body Press"): continue
            so, sd = m["offStat"] or ("atk" if m["cat"] == "Physical" else "spa"), m["defStat"] or ("def" if m["cat"] == "Physical" else "spd")
            (x, ox, wo), (y, dy, wd) = spreads(a, so, False), spreads(d, sd, True)
            if y.ability in ("Disguise", "Ice Face") or x.ability in ("Protean", "Libero"): continue
            e = damage(x, y, mv, wx, max(ha, .01), h0, burn, .925, b) * (1.5 if crit else 1) / y.stats["hp"]
            if e < .05 or h0 - h1 < .04: continue
            r = np.log((h0 - h1) / e); q = "p2" if p == "p1" else "p1"
            G["does", p, a, m["cat"]].append((r, ox, wo, dy, wd, boost(a, m))); G["takes", q, d, m["cat"]].append((r, dy, wd, ox, wo, boost(a, m)))
        for (side, p, n, cat), L in G.items():
            sp = species(n)
            if sp["mega"]: continue
            shown = items.get((p, n), set())
            for it, (s_, c_, f) in NEW.items():
                if (s_, c_) != (side, cat): continue
                if shown and it not in shown or s_ == "does" and (not free[p, n] or status[p, n]) or s_ == "takes" and status[p, n]:
                    ev[it][sp["name"]].append((1., 0.)); continue
                if it in shown: ev[it][sp["name"]].append((0., 1.)); continue
                sg = 1 if side == "does" else -1; own, wown = L[0][1], L[0][2]; l0, l1 = np.array(wown), np.array(wown)      # own spread is the same in every hit
                for r, _, _, ot, wt, mult in L:
                    g = lambda z: (1 - FAT) * np.exp(-.5 * (z / NOISE) ** 2) / NOISE + FAT
                    grid = lambda k: (g(r - (sg * own[:, None] - sg * ot[None]) - np.log(k)) * wt[None]).sum(1)
                    a0 = sum(w * grid(k) for k, w in mult.items()); a1 = grid(f) if side == "does" else sum(w * grid(k / f) for k, w in mult.items()); l0 = l0 * a0; l1 = l1 * a1
                z = max(l0.sum(), l1.sum(), 1e-300); ev[it][sp["name"]].append((l0.sum() / z, l1.sum() / z))
    return ev

def named(logs):
    """{name: {item: times}}: items shown by something that shows any item (Knock Off, Frisk, Poltergeist), so without favouring one of them"""
    C = defaultdict(lambda: defaultdict(int))
    for log in logs:
        act = {}; seen = set()
        for ln in log.split("\n"):
            q = ln.split("|"); it = None
            if len(q) < 4: continue
            k = q[2][:2]
            if q[1] in ("switch", "drag", "detailschange"): act[k] = q[3].split(",")[0]
            elif q[1] == "-enditem" and "Knock Off" in ln or q[1] == "-item" and "Frisk" in ln: it = q[3]
            elif q[1] == "-activate" and "Poltergeist" in ln: it = q[-1]
            if it and (k, act.get(k)) not in seen and tid(act.get(k) or "") in SPECIES: seen.add((k, act[k])); C[species(act[k])["name"]][it] += 1
    return C

def learn(logs):
    """what `sets.item_odds` needs"""
    return fit(collect(logs), named(logs))

def fit(ev, shown=None, strength=10., steps=200):
    """{name: {item: share}}: EM with a Beta prior around the share of all Pokemon, then the items that were named"""
    out = defaultdict(dict)
    for it, D in ev.items():
        def em(L, prior, k):
            L = np.array(L); p = max(prior, .01)
            for _ in range(steps): w = p * L[:, 1] / np.maximum((1 - p) * L[:, 0] + p * L[:, 1], 1e-300); p = (w.sum() + k * prior) / (len(L) + k)
            return float(p)
        every = [x for L in D.values() for x in L]
        if not every: continue
        g = em(every, 0., 0.)
        for n, L in D.items():
            if len(L) >= MIN:
                p = em(L, g, strength); c = (shown or {}).get(n, {}); p = (strength * p + c.get(it, 0)) / (strength + sum(c.values()))
                if p >= .01: out[n][it] = round(p, 4)
        out["*"][it] = round(g, 4)
    return dict(out)
