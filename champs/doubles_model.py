"""Doubles battle model: hierarchical Bayesian Markov model of what each opposing Pokemon does next.

For every active Pokemon: P(attack / status / protect / switch | KO threat from both foes, own KO power, speed, previous action,
species) as a chain of Dirichlet-multinomials; then which move (hidden-slot posterior x damage), which target, which switch.
"""
import json
from collections import defaultdict
import numpy as np
from .dex import DATA, ITEMS as ITEMS_, MOVES, SPECIES, tid, species
from .engine import Mon
from . import battle_model as B
from .live import foe_form, plain
from .doubles import State, U, PROTECT, FIRST, alive, threat, hit, is_spread, spd, legal, prio, STATUS

CATS = ("attack", "status", "protect", "switch")
ROOT = np.array([.58, .14, .17, .11])
HPF = lambda c: 0. if c.startswith("0") else float(c.split(" ")[0].split("/")[0]) / float((c.split(" ")[0].split("/") + ["100"])[1].rstrip("gyr") or 100)
ST = {"brn": "brn", "par": "par", "tox": "tox", "psn": "tox", "slp": "slp", "frz": "slp"}

class Tracker:
    """reads Showdown protocol lines and keeps both sides' public state"""
    def __init__(self):
        self.s = [dict(act=[None, None], mons={}, preview=[], tw=0, scr={}, dead=0, mega=False, sheet={}) for _ in (0, 1)]
        self.wx = self.ter = None; self.wxt = self.tert = self.tr = self.turn = 0; self.acted = set(); self.upkeep = True; self.recs = []; self.snap = None; self.winner = None; self.keep = False
    @staticmethod
    def nm(det):
        n = det.split(",")[0].replace("-*", ""); return SPECIES.get(tid(n), {}).get("battleOnly") or n
    def mon(self, ref):                                        # "p1a: Name"
        sd = int(ref[1]) - 1; sl = "ab".find(ref[2]); n = self.s[sd]["act"][sl] if sl >= 0 else None; return sd, sl, self.s[sd]["mons"].get(n)
    def feed(self, ln):
        q = ln.split("|")
        if len(q) < 2: return
        k = q[1]
        if k == "poke": self.s[int(q[2][1]) - 1]["preview"].append(plain(self.nm(q[3])) if tid(self.nm(q[3])) in SPECIES else self.nm(q[3])); return
        if k == "showteam": self._sheet(int(q[2][1]) - 1, "|".join(q[3:])); return
        if k == "win": self.winner = q[2]; return
        if k == "turn":
            for s in self.s:
                for n in s["act"]:
                    if n: m = s["mons"][n]; m["entry"] = m["new"]; m["new"] = False; m["prot"], m["pnow"] = m["pnow"], False
            self.turn = int(q[2]); self.acted, self.upkeep = set(), False
            for x in self.s: x["tw"] = max(0, x["tw"] - (self.turn > 1)); x["scr"] = {a: b - 1 for a, b in x["scr"].items() if b > 1}
            if self.turn > 1: self.tr, self.wxt, self.tert = max(0, self.tr - 1), max(0, self.wxt - 1), max(0, self.tert - 1)
            if self.keep: self.snap = self.view()
            return
        if k == "upkeep": self.upkeep = True; return
        if k == "-weather":
            w = {"SunnyDay": "Sun", "DesolateLand": "Sun", "RainDance": "Rain", "PrimordialSea": "Rain", "Sandstorm": "Sand", "Snow": "Snow", "Snowscape": "Snow", "Hail": "Snow"}.get(q[2])
            if "[upkeep]" not in ln: self.wxt = 5
            self.wx = w; return
        if k in ("-fieldstart", "-fieldend"):
            on = k == "-fieldstart"
            if "Trick Room" in q[2]: self.tr = 5 if on else 0
            for t in ("Grassy", "Psychic", "Electric", "Misty"):
                if t + " Terrain" in q[2]: self.ter, self.tert = (t, 5) if on else (None, 0)
            return
        if k in ("-sidestart", "-sideend"):
            x = self.s[int(q[2][1]) - 1]; on = k == "-sidestart"
            if "Tailwind" in q[3]: x["tw"] = 5 if on else 0
            for a, b in (("Reflect", "ref"), ("Light Screen", "ls"), ("Aurora Veil", "veil")):
                if a in q[3]: x["scr"].pop(b, None); x["scr"].update({b: 5} if on else {})
            return
        if len(q) < 3 or len(q[2]) < 3 or q[2][:2] not in ("p1", "p2") or q[2][2] not in "ab": return
        sd, sl, m = self.mon(q[2]); s = self.s[sd]
        if k in ("switch", "drag"):
            n = self.nm(q[3]); p = plain(n) if tid(n) in SPECIES else n; vol = k == "switch" and not self.upkeep and "[from]" not in ln and m and m["hp"] > 0 and (sd, sl) not in self.acted and self.turn > 0
            if vol: self._rec(sd, sl, "switch", p, None)
            if m: m.update(b={}, last=None, lock=0, taunt=0)
            isnew = p not in s["mons"]
            x = s["mons"].setdefault(p, dict(name=p, hp=1., st="", b={}, rev=set(), last=None, prev="entry", entry=True, new=True, prot=False, pnow=False, used=False, mega=False if s["mega"] else None, lock=0, taunt=0))
            if isnew and species(n)["mega"] if tid(n) in SPECIES else False: x["mega"] = True
            x.update(hp=HPF(q[4]) if len(q) > 4 else 1., b={}, last=None, entry=True, new=True, prev="switch" if vol else "entry", prot=False, pnow=False); s["act"][sl] = p; self.acted.add((sd, sl)) if vol else None
            if len(q) > 4 and " " in q[4]: x["st"] = ST.get(q[4].split(" ")[1], "")
            return
        if not m: return
        if k == "swap": s["act"].reverse(); return
        if k == "detailschange":
            n = self.nm(q[3])
            if tid(n) in SPECIES and species(n)["mega"]:
                m["mega"] = s["mega"] = True
                for o in s["mons"].values():
                    if o["mega"] is None: o["mega"] = False
        elif k == "move":
            mv = tid(q[3])
            if mv not in MOVES: return
            M = MOVES[mv]; own = "[from]" not in ln
            if own and mv != "struggle":
                if m["mega"] is None: m["mega"] = False
                m["rev"].add(M["name"]); m["last"] = M["name"]
                if mv in PROTECT: m["pnow"] = True
                if (sd, sl) not in self.acted:
                    self.acted.add((sd, sl)); c = "protect" if mv in PROTECT else "status" if M["cat"] == "Status" else "attack"; t = None
                    if len(q) > 4 and len(q[4]) > 2 and q[4][:2] in ("p1", "p2") and q[4][2] in "ab" and M["target"] in ("normal", "any", "adjacentFoe"):
                        t = "ab".index(q[4][2]) if int(q[4][1]) - 1 != sd else 2
                    self._rec(sd, sl, c, M["name"], t); m["prev"] = c
        elif k == "cant": self.acted.add((sd, sl))
        elif k in ("-damage", "-heal", "-sethp") and len(q) > 3:
            m["hp"] = HPF(q[3])
        elif k == "faint": m["hp"] = 0.; s["dead"] += 1
        elif k in ("-boost", "-unboost"): m["b"][q[3]] = max(-6, min(6, m["b"].get(q[3], 0) + int(q[4]) * (1 if k == "-boost" else -1)))
        elif k == "-setboost": m["b"][q[3]] = int(q[4])
        elif k in ("-clearboost", "-clearnegativeboost"): m["b"] = {a: b for a, b in m["b"].items() if b > 0} if "neg" in k else {}
        elif k == "-status": m["st"] = ST.get(q[3], "")
        elif k == "-curestatus": m["st"] = ""
        elif k == "-enditem": m["used"] = True
    def _sheet(self, sd, packed):
        for t in packed.split("]"):
            f = t.split("|")
            if len(f) < 5: continue
            n = f[1] or f[0]
            if tid(n) not in SPECIES: continue
            it = f[2]; self.s[sd]["sheet"][plain(species(n)["name"])] = dict(item=next((v["name"] for k, v in B_ITEMS.items() if k == tid(it)), it), ability=f[3], moves=[MOVES[tid(x)]["name"] for x in f[4].split(",") if tid(x) in MOVES])
    def _rec(self, sd, sl, cat, what, target):
        if self.keep and self.snap: self.recs.append(dict(snap=self.snap, side=sd, slot=sl, cat=cat, what=what, target=target))
    def view(self):
        c = lambda m: {**m, "b": dict(m["b"]), "rev": tuple(sorted(m["rev"]))}
        return dict(s=[dict(act=list(x["act"]), mons={n: c(m) for n, m in x["mons"].items()}, preview=list(x["preview"]), tw=x["tw"], scr=dict(x["scr"]), dead=x["dead"], sheet=x["sheet"]) for x in self.s],
                    wx=self.wx, wxt=self.wxt, ter=self.ter, tert=self.tert, tr=self.tr)
from .dex import ITEMS as B_ITEMS

def foe_mon(form, rev=(), sheet=None):
    p, _ = B.profile(form)
    if sheet:
        sp = species(form); return _mk(p, tuple(sheet["moves"]), p.ability if sp["mega"] else _abil(sheet["ability"], p), sheet["item"])
    bel = B.slot_belief(form, rev); return _mk(p, tuple(sorted(bel, key=lambda m: -bel[m])[:4]), p.ability, p.item)
_M = {}
def _abil(a, p):
    return next((x for x in p.sp["abilities"] if tid(x) == tid(a)), p.ability)
def _mk(p, mv, ab, it):
    k = (p.name, mv, ab, it)
    if k not in _M: _M[k] = Mon(p.name, it, ab, mv, p.spread)
    return _M[k]

def build(v, me, sets=None, size=4):
    """view -> (State with `me` as side 0, {bench name: P(it was picked)} for side 1). sets: our real Mons by plain name"""
    S = State(); order = (me, 1 - me); pres = {}
    S.wx, S.wxt, S.ter, S.tert, S.tr = v["wx"], v["wxt"], v["ter"], v["tert"], v["tr"]
    for i, sd in enumerate(order):
        x = v["s"][sd]; S.tw[i], S.scr[i] = x["tw"], dict(x["scr"])
        def mk(n, m):
            it = m.get("item") if m else None                            # shown in this match ('' = nothing left)
            if i == 0 and sets: mon = sets[n]
            else: mon = foe_mon(foe_form(n, False if it and m["mega"] is None and not ITEMS_[tid(it)]["mega"] else m["mega"] if m else (False if any(q["mega"] for q in x["mons"].values()) else None)), m["rev"] if m else (), x["sheet"].get(n))
            u = U(mon, m["hp"] if m else 1.)
            if m: u.b, u.st, u.entered, u.prot, u.last, u.lock, u.taunt = dict(m["b"]), m["st"], m["entry"], m["prot"], m["last"], m["lock"], m["taunt"]; u.evo = m["evo"] if "evo" in m else m["mega"] is True
            if it and not (i == 0 and sets) and not mon.mega: u.mon = _mk(mon, mon.moves, mon.ability, it)
            if m: u.perish = m.get("perish", 0)
            if m and (m["used"] or it == "") and not u.mon.mega:
                from .doubles import spend
                spend(u)
            return u
        for sl in (0, 1):
            n = x["act"][sl]
            if n and x["mons"][n]["hp"] > 0: S.act[i][sl] = mk(n, x["mons"][n])
        on = set(x["act"]); known = [n for n in x["mons"]]
        S.bench[i] = [mk(n, m) for n, m in x["mons"].items() if n not in on and m["hp"] > 0]
        if i == 0 and sets: S.bench[0] += [U(sets[n]) for n in sets if n not in x["mons"]]
        else:
            slots = size - len(known); un = [n for n in x["preview"] if n not in x["mons"] and tid(n) in SPECIES]
            un = [n for n in un if species(n)["base"] not in {species(k)["base"] for k in known}]
            for u in S.bench[i]: pres[u.name] = 1.
            if slots > 0 and un:
                q = [mk(n, None) for n in un]; S.bench[i] += q; S.hidden[i] = slots - len(q)
                for u in q: pres[u.name] = min(1., slots / len(un))
    return S, pres

bk = lambda x: 0 if x < .5 else 1 if x < 1 else 2
def feats(S, sl, prev):
    u = S.act[1][sl]; F = [S.act[0][j] for j in alive(S, 0)]
    thr = sum(threat(S, f, 0, u) for f in F) / max(u.hp, .02); pw = max((threat(S, u, 1, f) / max(f.hp, .02) for f in F), default=0); fast = int(sum(spd(S, u, 1) > spd(S, f, 0) for f in F) * 2 >= max(1, len(F)))
    return (bk(thr), bk(pw), fast, prev)

class Model:
    def __init__(self):
        z = lambda: np.zeros(4); self.c = [z(), defaultdict(z), defaultdict(z), defaultdict(z)]; self.mv = defaultdict(float); self.en = defaultdict(float); self.n = 0.
        self.k = (10., 20., 20., 30.); self.beta, self.km, self.rho, self.bt, self.bs = 3., 10., 0., 2., .5; self.ke = 20.
    @staticmethod
    def keys(st, sp): return ((), st[:3], st, (species(sp)["base"], st[3] if st[3] in ("entry", "protect") else "other"))
    def cats(self, st, sp, mask):
        prior = ROOT.copy()
        if self.n == 0: prior = prior * np.exp([.25 * st[1], .1, .35 * st[0] - (9 if st[3] == "protect" else 0), .3 * st[0] - .3 * st[1]]); prior /= prior.sum()
        N = 0
        for l, key in enumerate(self.keys(st, sp)):
            c = self.c[l] if l == 0 else self.c[l].get(key, np.zeros(4)); N = c.sum() + self.k[l]; prior = (c + self.k[l] * prior) / N
        p = prior * mask; return (p / p.sum() if p.sum() else np.array(mask) / sum(mask)), N
    def moves(self, f):
        """{cat: {move: p}} from features"""
        b = species(f["actor"])["base"]; out = {}
        for cat, ms in f["opts"].items():
            q = np.array([bel * np.exp(self.beta * d if cat == "attack" else 0) for _, bel, d in ms]); q /= q.sum(); c = np.array([self.mv.get((b, m), 0.) for m, _, _ in ms])
            q = (c + self.km * q) / (c.sum() + self.km)
            if f.get("entered") and self.en: c = np.array([self.en.get((b, m), 0.) for m, _, _ in ms]); q = (c + self.ke * q) / (c.sum() + self.ke)      # just came in: Fake Out is possible now, and only now
            for i, (m, _, _) in enumerate(ms):
                if m == f["last"] and cat != "protect": q[i] *= np.exp(self.rho)
            out[cat] = dict(zip([m for m, _, _ in ms], q / q.sum()))
        return out
    def target(self, f, m):
        d = f["tg"].get(m)
        if not d or len(d) == 1: return {(list(d)[0] if d else None): 1.}
        q = np.array([np.exp(self.bt * x) for x in d.values()]); return dict(zip(d, q / q.sum()))
    def switch(self, f):
        q = np.array([w * np.exp(self.bs * v) for w, v in f["bench"].values()]); return dict(zip(f["bench"], q / q.sum())) if len(q) else {}
    def mask(self, f): return [int("attack" in f["opts"]), int("status" in f["opts"]), int("protect" in f["opts"]), int(bool(f["bench"]))]
    def add(self, f, cat, what, w=1.):
        i = CATS.index(cat)
        for l, key in enumerate(self.keys(f["st"], f["actor"])): (self.c[0] if l == 0 else self.c[l][key])[i] += w
        if i < 3:
            self.mv[(species(f["actor"])["base"], what)] += w
            if f.get("entered", f["st"][3] == "entry"): self.en[(species(f["actor"])["base"], what)] += w
        self.n += w
    def predict(self, S, pres, prevs):
        """[{action: p}, {action: p}] for side 1's two slots"""
        out = []
        for sl in (0, 1):
            u = S.act[1][sl]
            if not u or u.hp <= 0: out.append({}); continue
            f = features(S, sl, prevs[sl], pres); p, _ = self.cats(f["st"], f["actor"], self.mask(f)); mv = self.moves(f); d = {}
            for i, c in enumerate(CATS[:3]):
                for m, q in mv.get(c, {}).items():
                    for t, r in self.target(f, m).items(): d[("move", m, t)] = p[i] * q * r
            for n, q in self.switch(f).items(): d[("switch", n, None)] = p[3] * q
            out.append(dict(sorted(d.items(), key=lambda z: -z[1])))
        return out
    def losses(self, F):
        L = [[], [], [], []]
        for j, (f, cat, what, t) in enumerate(F):
            i = CATS.index(cat); mk = self.mask(f)
            if not mk[i]: mk[i] = 1
            L[0].append((j, -np.log(max(self.cats(f["st"], f["actor"], mk)[0][i], 1e-4))))
            if i < 3:
                L[1].append((j, -np.log(self.moves(f).get(cat, {}).get(what, 0) * .99 + .0005)))
                if t in (0, 1) and len(f["tg"].get(what, {})) == 2: L[2].append((j, -np.log(max(self.target(f, what)[t], 1e-3))))
            elif len(f["bench"]) > 1: L[3].append((j, -np.log(max(sum(q for n, q in self.switch(f).items() if species(n)["base"] == species(what)["base"]), 1e-3))))
        return L
    def ll(self, F, j): x = self.losses(F)[j]; return float(np.mean([v for _, v in x])) if x else 0.
    def tune(self, V):
        for l in (1, 2, 3):
            def ev(k): self.k = self.k[:l] + (k,) + self.k[l + 1:]; return self.ll(V, 0)
            ev(min((5., 20., 80., 300., 2000.), key=ev))
        for a, g, j in (("beta", (0, 1, 2, 3, 5, 8), 1), ("km", (3., 10., 30., 100., 1000.), 1), ("rho", (-1, -.5, 0, .5, 1), 1), ("ke", (3., 10., 30., 100., 1000.), 1), ("bt", (0, 1, 2, 3, 5), 2), ("bs", (0, .5, 1, 2), 3)):
            def ev(v): setattr(self, a, v); return self.ll(V, j)
            ev(min(g, key=ev))

def features(S, sl, prev, pres, rev=None):
    u = S.act[1][sl]; F = alive(S, 0); sheet = None
    form = u.name; bel = B.slot_belief(form, tuple(rev)) if rev is not None else {m: 1. for m in u.mon.moves}
    if (tid(u.mon.item or "").startswith("choice") or u.lock) and u.last in bel: bel = {u.last: 1.}
    opts, tg = {}, {}
    for m, b in bel.items():
        mv = tid(m); M = MOVES[mv]
        if b < .01 or mv in FIRST and not u.entered or u.taunt and M["cat"] == "Status": continue
        cat = "protect" if mv in PROTECT else "status" if M["cat"] == "Status" else "attack"; d = 0.
        if M["target"] in ("normal", "any", "adjacentFoe") and not is_spread(S, u, M): tg[m] = {j: min(1., hit(S, u, 1, S.act[0][j], mv) / max(S.act[0][j].hp, .02)) if cat == "attack" else 0. for j in F}; d = max(tg[m].values(), default=0.)
        elif cat == "attack": d = min(1., sum(min(1., hit(S, u, 1, S.act[0][j], mv, len(F) > 1) / max(S.act[0][j].hp, .02)) for j in F))
        if mv == "tailwind" and S.tw[1]: b *= .03                       # it would fail
        opts.setdefault(cat, []).append((m, b, d * M["acc"] / 100))
    bench = {}
    for n in S.bench[1]:
        if n.hp > 0: bench[n.name] = (pres.get(n.name, 1.), sum(min(1, threat(S, n, 1, S.act[0][j])) - min(1, threat(S, S.act[0][j], 0, n)) for j in F))
    return dict(st=feats(S, sl, prev), actor=form, opts=opts, tg=tg, bench=bench, last=u.last, entered=u.entered)

def featurise(r):
    """record -> (features, cat, what, target) as the opponent sees it"""
    S, pres = build(r["snap"], 1 - r["side"]); u = S.act[1][r["slot"]]
    if not u or not alive(S, 0): return None
    x = r["snap"]["s"][r["side"]]; m = x["mons"][x["act"][r["slot"]]]
    f = features(S, r["slot"], m["prev"], pres, tuple(x["sheet"][m["name"]]["moves"]) if m["name"] in x["sheet"] else m["rev"]); return f, r["cat"], r["what"], r["target"]

def parse(log):
    t = Tracker(); t.keep = True
    for ln in log.split("\n"): t.feed(ln)
    rev = {f"p{i + 1}": {foe_form(n, m["mega"] or False): tuple(s["sheet"][n]["moves"]) if n in s["sheet"] else tuple(m["rev"]) for n, m in s["mons"].items() if tid(n) in SPECIES} for i, s in enumerate(t.s)}
    return t.recs, t.winner, rev

def train(folder=None):
    P, bad = [], []
    for f in sorted((folder or DATA / "replays").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        try: P.append((d.get("time", 0), parse(d["log"])))
        except (KeyError, IndexError, ValueError, TypeError) as e: bad.append(f"{f.name}: {e!r}")
    if bad: print(f"skipped {len(bad)} unreadable logs, e.g. {bad[0]}")
    P.sort(key=lambda q: q[0]); n = len(P)
    if n < 20: raise SystemExit(f"Only {n} usable replays; need at least 20 (500+ recommended).")
    a, b = int(.7 * n), int(.85 * n)
    def F(ps):
        out = []
        for _, (rs, *_r) in ps:
            g = []
            for r in rs:
                try: x = featurise(r)
                except (KeyError, ValueError): x = None
                if x: g.append(x)
            out.append(g)
        return out
    flat = lambda G: [x for g in G for x in g]
    B.set_learned(B.learn_moves([p for _, p in P[:a]])); T, V = F(P[:a]), F(P[a:b]); m = Model()
    for x in flat(T): m.add(*x[:3])
    m.tune(flat(V)); B.set_learned(B.learn_moves([p for _, p in P[:b]])); X = F(P[b:])
    for x in flat(V): m.add(*x[:3])
    test = flat(X); battle = [i for i, g in enumerate(X) for _ in g]; L = m.losses(test)
    g = (m.c[0] + 1) / (m.c[0].sum() + 4); base = Model(); base.beta = base.bt = base.bs = base.rho = 0.; L0 = base.losses(test)
    L0[0] = [(j, -np.log(g[CATS.index(c)] / max(sum(q for q, k in zip(g, m.mask(f)) if k), g[CATS.index(c)]))) for j, (f, c, *_) in enumerate(test)]
    mean = lambda x: float(np.mean([v for _, v in x])) if x else float("nan"); rng = np.random.default_rng(0)
    print(f"{n} battles; tested on the newest {len(test)} decisions (log-loss, lower is better)")
    for t, x, y in zip(("attack/status/protect/switch", "which move", "which target", "which switch"), L, L0):
        if x: lo, hi = B._gain(y, x, battle, rng); print(f"  {t:29s} model {mean(x):.3f}   simple baseline {mean(y):.3f}   gain {mean(y) - mean(x):+.3f} (95%: {lo:+.3f} to {hi:+.3f})")
    print(f"  settings k={m.k} beta={m.beta} km={m.km} rho={m.rho} target={m.bt} switch={m.bs}")
    for x in test: m.add(*x[:3])
    for o in observations(): m.add(dict(st=tuple(o["st"]), actor=o["actor"], entered=o.get("entered", o["st"][3] == "entry")), o["cat"], o["what"], o.get("w", 3.))
    B.set_learned(B.learn_moves([p for _, p in P])); save(m); return m

def follow(md, S0, pres):
    """what they would do a turn later, for the second turn of decide()"""
    names = [u.name if u else None for u in S0.act[1]]
    def f(S, h):
        kind = lambda a: "entry" if a is None else "switch" if a[0] == "switch" else "protect" if tid(a[1]) in PROTECT else "status" if MOVES[tid(a[1])]["cat"] == "Status" else "attack"
        return md.predict(S, pres, [kind(h[sl]) if S.act[1][sl] and (S.act[1][sl].name == names[sl] or h[sl] and h[sl][0] == "switch") else "entry" for sl in (0, 1)])
    return f

def observations():
    p = DATA / "observations.jsonl"; return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

def save(m):
    d = dict(c0=m.c[0].tolist(), c=[[[list(k), v.tolist()] for k, v in t.items()] for t in m.c[1:]], mv=[[*k, v] for k, v in m.mv.items()], en=[[*k, v] for k, v in m.en.items()], ke=m.ke, n=m.n, k=m.k, p=[m.beta, m.km, m.rho, m.bt, m.bs], learned=B.LEARNED or {})
    (DATA / "battle_model.json").write_text(json.dumps(d), encoding="utf-8")

def load():
    p = DATA / "battle_model.json"; m = Model()
    if not p.exists(): return m
    d = json.loads(p.read_text(encoding="utf-8")); m.c[0] = np.array(d["c0"])
    for t, rows in zip(m.c[1:], d["c"]):
        for k, v in rows: t[tuple(k)] = np.array(v)
    for s, mv, v in d["mv"]: m.mv[(s, mv)] = v
    for s, mv, v in d.get("en", ()): m.en[(s, mv)] = v
    m.ke = d.get("ke", m.ke)
    m.n, m.k = d["n"], tuple(d["k"]); m.beta, m.km, m.rho, m.bt, m.bs = d["p"]; return m
