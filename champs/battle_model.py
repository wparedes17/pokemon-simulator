"""STEP 3 - hierarchical Bayesian Markov model of the opponent's next action.

State before a turn (for the player we predict, "actor"):
  threat  how hard the foe can hit the actor now   0 <50% of its remaining HP | 1 50-99% | 2 KO
  power   how hard the actor can hit the foe       same buckets
  faster  actor moves first?
  prev    actor's previous action: entry (just sent in after a KO/lead) | attack | status | switch

P(attack / status / switch | state) is a chain of Dirichlet-multinomials, each level's posterior mean being the
next level's prior:   root -> (threat,power,faster) -> + prev -> + species
Then, given the class:
  which move    posterior over the 4 hidden slots (usage prior + revealed moves) x exp(beta*damage), shrunk with counts
  which switch  P(on the picked 3) x exp(beta_s * 1v1 score against the foe)
"""
import json
from collections import defaultdict
from functools import lru_cache
import numpy as np
from .dex import DATA, MOVES, SPECIES, tid, species
from .engine import Mon, damage, move_table, speed, duel, field_weather, priority, usable
from .sets import stats, infer_sets, item_odds, set_seen, set_hidden
from .team_builder import _stat_name
from . import memory as R, sets as SETS
import sys

CATS = ("attack", "status", "switch")
SOFT = R.soft
ROOT_PRIOR = np.array([.62, .18, .20])        # hand-set starting guess, washed out by data
GENERIC = {"Normal": "Body Slam", "Fire": "Flamethrower", "Water": "Surf", "Electric": "Thunderbolt", "Grass": "Energy Ball", "Ice": "Ice Beam",
           "Fighting": "Close Combat", "Poison": "Sludge Bomb", "Ground": "Earthquake", "Flying": "Air Slash", "Psychic": "Psychic", "Bug": "Bug Buzz",
           "Rock": "Stone Edge", "Ghost": "Shadow Ball", "Dragon": "Dragon Pulse", "Dark": "Dark Pulse", "Steel": "Flash Cannon", "Fairy": "Moonblast"}

LEARNED = None        # {pokemon: {move: share of appearances in which it was revealed}}, learned from replays

def set_learned(d):
    global LEARNED
    LEARNED = d; profile.cache_clear(); _best.cache_clear(); _duel.cache_clear()

def _learned(name):
    global LEARNED
    if LEARNED is None:
        p = DATA / "battle_model.json"; LEARNED = json.loads(p.read_text(encoding="utf-8")).get("learned", {}) if p.exists() else {}
    return LEARNED.get(name, {})

def learn_moves(parsed, min_seen=3):
    """what each Pokemon reveals in these battles; fills in Pokemon and moves missing from the usage stats"""
    seen, rev = defaultdict(int), defaultdict(lambda: defaultdict(int))
    for *_, reveals in parsed:
        for side in reveals.values():
            for n, ms in side.items():
                if tid(n) not in SPECIES: continue
                n = species(n)["name"]; seen[n] += 1
                for m in ms: rev[n][m] += 1
    return {n: {m: c / k for m, c in rev[n].items() if c >= 2} for n, k in seen.items() if k >= min_seen}

def learn_items(logs, least=10):
    """items the game showed, per Pokemon: {name: {"n": appearances, "items": {item: appearances where it showed}}}"""
    import re; seen, got = defaultdict(int), defaultdict(lambda: defaultdict(int))
    for log in logs:
        act, app, hit = {}, set(), set()
        for ln in log.split("\n"):
            q = ln.split("|")
            if len(q) < 4: continue
            who = q[2][:3]
            if q[1] in ("switch", "drag", "detailschange", "replace"): n = q[3].split(",")[0]; act[who] = n; app.add((who[:2], n)); continue
            it = None
            if q[1] == "-enditem" and not any("[from]" in x and "Knock Off" not in x for x in q[4:]) or q[1] == "-item" and not any("[from]" in x for x in q[4:]): it = q[3]
            else:
                r = re.search(r"\[from\] item: ([^|]+)", ln)
                if r:
                    it = r[1]; of = re.search(r"\[of\] (p[12][ab])", ln)
                    if of and q[1] == "-damage": who = of[1]
            if it and who in act: hit.add((who[:2], act[who], it))
        for _, n in app: seen[n] += 1
        for _, n, it in hit: got[n][it] += 1
    return {species(n)["name"]: {"n": k, "items": dict(got[n])} for n, k in seen.items() if k >= least and tid(n) in SPECIES}

def _guess_spread(sp):
    b = sp["bs"]; phys = b["atk"] >= b["spa"]
    return ("Jolly:2/32/0/0/0/32" if phys else "Timid:2/0/0/32/0/32") if b["spe"] >= 75 else ("Adamant:32/32/2/0/0/0" if phys else "Modest:32/0/2/32/0/0")

@lru_cache(maxsize=None)
def profile(name):
    """(Mon with its plausible moves, {move: P(on the set)})"""
    S = stats()["pokemon"]; nm = species(name)["name"]
    if nm in S:
        b = infer_sets(nm, 1)[0]
        mv = {m: min(p, .995) for m, p in sorted(S[nm]["moves"].items(), key=lambda q: -q[1]) if tid(m) in MOVES and p >= .01}
        for m, p in _learned(nm).items(): mv[m] = max(mv.get(m, 0), min(p, .95))
        return Mon(nm, b.item, b.ability, tuple(mv), b.spread, b.usage), mv
    sp = species(nm); mv = {m: min(max(p, .02), .95) for m, p in _learned(nm).items()} or {GENERIC[t]: .7 for t in sp["types"]}   # new this season
    it = sp["stone"] or next((i for i, p in item_odds(nm).items() if p >= .3 and i != "Nothing"), "")
    return Mon(nm, it, sp["abilities"][0], tuple(mv), _guess_spread(sp)), mv

def slot_belief(name, revealed=()):
    """P(move is on the set | moves already seen)"""
    _, prior = profile(name); rev = {MOVES[tid(m)]["name"] for m in revealed if tid(m) in MOVES}
    left = max(0, 4 - len(rev)); rest = {m: p for m, p in prior.items() if m not in rev}
    if rest and left:
        lo, hi = 1e-3, 1e3                                  # scale the odds so expected unrevealed moves = free slots
        tgt = min(left, len(rest) * .97)
        f = lambda k: sum(k * p / (1 - p + k * p) for p in rest.values())
        for _ in range(50):
            mid = (lo * hi) ** .5; lo, hi = (mid, hi) if f(mid) < tgt else (lo, mid)
        rest = {m: lo * p / (1 - p + lo * p) for m, p in rest.items()}
    else: rest = {}
    return {**{m: 1.0 for m in rev}, **rest}

@lru_cache(maxsize=200000)
def _best(att, dfn, ah, dh, revealed):
    """actor's plausible best hit as a fraction of defender max HP (weights unlikely moves down)"""
    a, _ = profile(att); d, _ = profile(dfn); bel = slot_belief(att, revealed); w = field_weather(a, d)
    m = Mon(a.name, a.item, a.ability, tuple(bel), a.spread)
    t = [(x[0], x[1]) for x in move_table(m, d, w, ah / 100, dh / 100)]
    return tuple(t), max((x for n, x in t if bel[n] >= .25), default=0.0)

def bucket(x): return 0 if x < .5 else 1 if x < 1 else 2

def state(actor, foe, ah, fh, prev, rev_a=(), rev_f=()):
    ah, fh = max(1, int(round(ah / 5.) * 5) or 1), max(1, int(round(fh / 5.) * 5) or 1)
    thr = _best(foe, actor, fh, ah, tuple(sorted(rev_f)))[1] / (ah / 100); pw = _best(actor, foe, ah, fh, tuple(sorted(rev_a)))[1] / (fh / 100)
    a, f = profile(actor)[0], profile(foe)[0]; w = field_weather(a, f)
    return (bucket(thr), bucket(pw), int(speed(a, w) > speed(f, w)), prev)

# ---------------------------------------------------------------- replay parsing
def parse_log(log):
    """yield one record per voluntary decision found in a Showdown log"""
    S = {p: dict(act=None, hp=100.0, prev="entry", last=None, seen={}, rev=defaultdict(set), preview=[], dead=0) for p in ("p1", "p2")}
    recs, snap, acted, upkeep, winner = [], None, {}, False, None
    def nm(det):
        n = det.split(",")[0].replace("-*", ""); return SPECIES.get(tid(n), {}).get("battleOnly") or n   # Mimikyu-Busted -> Mimikyu
    def snapshot():
        return {p: dict(act=s["act"], hp=s["hp"], prev=s["prev"], last=s["last"], rev=tuple(s["rev"][s["act"]]) if s["act"] else (), dead=s["dead"],
                        seen={k: v for k, v in s["seen"].items()}, preview=list(s["preview"])) for p, s in S.items()}
    for ln in log.split("\n"):
        q = ln.split("|")
        if len(q) < 2: continue
        k = q[1]
        if k == "poke": S[q[2]]["preview"].append(nm(q[3]))
        elif k == "win": winner = q[2]
        elif k == "turn":
            for p in S:
                if p in acted and acted[p]: S[p]["prev"] = acted[p]
            snap, acted, upkeep = snapshot(), {}, False
        elif k == "upkeep": upkeep = True
        elif len(q) > 2 and q[2][:2] in S:
            p = q[2][:2]; s = S[p]; o = S["p2" if p == "p1" else "p1"]
            forced = any("[from]" in x for x in q[3:])
            if k in ("switch", "drag"):
                new = nm(q[3])
                if s["act"] and s["hp"] > 0: s["seen"][s["act"]] = s["hp"]
                vol = k == "switch" and snap and not upkeep and not forced and p not in acted and s["hp"] > 0
                if vol:
                    recs.append(dict(side=p, snap=snap, cat="switch", what=new)); acted[p] = "switch"
                elif snap and (upkeep or s["hp"] <= 0): acted[p] = None; s["prev"] = "entry"
                s["last"] = None; s["act"] = new; s["hp"] = _hp(q[4]) if len(q) > 4 else 100.0; s["seen"][new] = s["hp"]
            elif k == "detailschange":
                old, new = s["act"], nm(q[3])
                if old == new: continue
                s["rev"][new] |= s["rev"][old]; s["seen"].pop(old, None); s["act"] = new; s["seen"][new] = s["hp"]
                if snap and p not in acted: snap[p]["mega_to"] = new
            elif k == "move":
                mv = tid(q[3])
                if mv in MOVES and not forced:
                    if snap and p not in acted and mv != "struggle":
                        c = "status" if MOVES[mv]["cat"] == "Status" else "attack"
                        recs.append(dict(side=p, snap=snap, cat=c, what=MOVES[mv]["name"])); acted[p] = c
                    s["rev"][s["act"]].add(MOVES[mv]["name"]); s["last"] = MOVES[mv]["name"]
            elif k == "cant": acted.setdefault(p, None)
            elif k in ("-damage", "-heal", "-sethp") and len(q) > 3: s["hp"] = _hp(q[3]); s["seen"][s["act"]] = s["hp"]
            elif k == "faint": s["hp"] = 0.0; s["dead"] += 1; s["seen"][s["act"]] = 0.0
    return recs, winner, {p: S[p]["preview"] for p in S}, {p: {n: tuple(v) for n, v in S[p]["rev"].items() if n} | {n: () for n in S[p]["seen"] if n not in S[p]["rev"]} for p in S}

def _hp(x):
    x = x.split(" ")[0]
    if x.startswith("0"): return 0.0
    a, _, b = x.partition("/"); return 100 * float(a) / float(b.rstrip("gyr") or 100)      # 50/100y: colour hint

def featurise(r, team_size=3):
    p = r["side"]; o = "p2" if p == "p1" else "p1"; a, f = r["snap"][p], r["snap"][o]
    if not a["act"] or not f["act"] or a["hp"] <= 0 or f["hp"] <= 0: return None
    an, fn = a.get("mega_to", a["act"]), f["act"]
    for x in (an, fn):
        if tid(x) not in SPECIES: return None
    bench = _bench(an, a["seen"], a["preview"], team_size, a["dead"])
    return dict(st=state(an, fn, a["hp"], f["hp"], a["prev"], a["rev"], f["rev"]), frev=f["rev"], flast=f["last"], hps={n: h for n, h in a["seen"].items() if h > 0 and tid(n) in SPECIES}, dead=a["dead"], odead=f["dead"], actor=an, foe=fn, ah=a["hp"], fh=f["hp"], rev=a["rev"], last=a["last"],
                bench=bench, cat=r["cat"], what=r["what"])

def _bench(active, seen, preview, size, dead):
    """{pokemon: P(it can come in)}"""
    ab = species(active)["base"]; out = {}
    alive = [n for n, h in seen.items() if h > 0 and tid(n) in SPECIES and species(n)["base"] != ab]
    for n in alive: out[n] = 1.0
    known = {species(n)["base"] for n in seen if tid(n) in SPECIES} | {ab}
    un = [n for n in preview if tid(n) in SPECIES and species(n)["base"] not in known]; slots = size - len(known)
    if un and slots > 0:
        for n in un: out[n] = min(1, slots / len(un))
    return out

# ---------------------------------------------------------------- the model
HEAL = {k for k, m in MOVES.items() if m["cat"] == "Status" and m["heal"] and m["target"] in ("self", "allies", "adjacentAllyOrSelf")}

def heal_x(ah, thr):
    """HP left (five steps) and whether the next hit can KO it"""
    b = 0 if ah >= 99.5 else 1 if ah >= 85 else 2 if ah >= 60 else 3 if ah >= 35 else 4; x = np.zeros(8); x[b] = 1; x[5] = thr == 1; x[6] = thr == 2; x[7] = thr == 2 and b >= 3; return x

def heal_rows(m, F):
    """[(x, log-odds the model gives to healing, did it heal, index)] for decisions where healing is possible"""
    H, m.H, out = m.H, None, []
    for j, f in enumerate(F):
        bel = slot_belief(f["actor"], f["rev"])
        if not any(tid(x) in HEAL and p > .1 for x, p in bel.items()): continue
        q = m.predict(f["actor"], f["foe"], f["ah"], f["fh"], f["st"][3], f["rev"], f["frev"], f["bench"], None, f.get("last"), f["hist"], f["seen"], f["flast"], f["hps"], (f["dead"], f["odead"]))[0]
        s = min(max(sum(v for (c, x), v in q.items() if c == "status" and tid(x) in HEAL), 1e-6), 1 - 1e-6); out.append((heal_x(f["ah"], f["st"][0]), np.log(s / (1 - s)), float(tid(f["what"]) in HEAL), j))
    m.H = H; return out

def fit_heal(rows, sd=1.):
    """logistic correction on top of the model's own log-odds, by Newton's method"""
    if len(rows) < 100: return None
    X = np.array([r[0] for r in rows]); b = np.array([r[1] for r in rows]); y = np.array([r[2] for r in rows]); h = np.zeros(X.shape[1])
    for _ in range(30): p = 1 / (1 + np.exp(-(b + X @ h))); d = np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X + np.eye(len(h)) / sd ** 2, X.T @ (y - p) - h / sd ** 2); h = h + d
    return h
# what the tables miss about single attacks: they count how often a move is used, not what it would do right now
SENSE = ("no damage", "no damage, seen", "first turn", "first turn, seen", "first turn missed") + tuple(f"priority {k} {t}" for k in ("KO", "hit") for t in ("safe", "hurt", "dying")) + ("KO safe", "KO hurt", "KO dying slower", "KO dying faster")
def sense(m, dmg, fh, thr, faster, fresh, seen):
    """features of the attack m (index in SENSE). dmg, fh: its damage and the HP of its target (fractions); thr: how hard the target can hit back;
    fresh: the attacker has just come in; seen: the move was already shown"""
    k = tid(m); x = np.zeros(len(SENSE)); t = ("safe", "hurt", "dying")[thr]
    if k in ("fakeout", "firstimpression"):
        if fresh: x[2] = 1; x[3] = seen
        else: x[4] = 1
        return x
    if dmg is not None and dmg <= 0: x[0] = 1; x[1] = seen; return x
    ko = (dmg or 0) >= fh
    if MOVES[k]["pri"] > 0: x[SENSE.index(f"priority {'KO' if ko else 'hit'} {t}")] = 1
    elif ko: x[SENSE.index(f"KO {t}" + ("" if thr < 2 else " faster" if faster else " slower"))] = 1
    return x

def sense_rows(m, F):
    """[(features of its attacks, model's log-probabilities, index of the one used, index in F)] for decisions to attack with a choice"""
    A, m.A, out = m.A, None, []
    for j, f in enumerate(F):
        if f["cat"] != "attack": continue
        q = m.moves(f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], None, f.get("last")).get("attack", {}); ms = list(q)
        if f["what"] in q and len(ms) > 1: out.append((m.senses(ms, f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], f.get("last"), f["st"]), np.log(np.maximum([q[x] for x in ms], 1e-9)), ms.index(f["what"]), j))
    m.A = A; return out

def fit_sense(rows, sd=1.5, steps=25):
    """conditional logit on top of the model's own probabilities, by Newton's method"""
    if len(rows) < 500: return None
    n = max(len(r[0]) for r in rows); X = np.zeros((len(rows), n, len(SENSE))); b = np.full((len(rows), n), -1e9); y = np.array([r[2] for r in rows]); i = np.arange(len(rows)); w = np.zeros(len(SENSE))
    for k, r in enumerate(rows): X[k, :len(r[0])] = r[0]; b[k, :len(r[1])] = r[1]
    goal = lambda w: float(np.log(R.soft(b + X @ w)[i, y] + 1e-300).sum() - (w @ w) / (2 * sd ** 2))
    for _ in range(steps):
        p = R.soft(b + X @ w); mu = np.einsum("ij,ijk->ik", p, X); g = (X[i, y] - mu).sum(0) - w / sd ** 2; H = np.einsum("ij,ijk,ijl->kl", p, X, X) - mu.T @ mu + np.eye(len(w)) / sd ** 2; d = np.linalg.solve(H, g); v0 = goal(w); z = 1.
        while z > 1e-4 and goal(w + z * d) < v0: z /= 2             # a full step can go much too far for things the tables call very rare
        w = w + z * d
        if np.abs(z * d).max() < 1e-4: break
    return w

class BattleModel:
    def __init__(self):
        z = lambda: np.zeros(3)
        self.c = [z(), defaultdict(z), defaultdict(z), defaultdict(z)]
        self.mv = defaultdict(float); self.n = 0.0
        self.k = (10., 20., 20., 30.); self.beta, self.km, self.beta_s, self.rho = 3.0, 10.0, 1.0, 0.0; self.kh, self.kr = 1e9, 0.0
        self.A = None                    # what an attack would do now changes how often it is used (fit_sense)
        self.H = None                    # healing depends on how much HP is missing (fit_heal)
        self.W = self.ws = None          # memory of the match: class correction and who comes in (memory.py)
    @staticmethod
    def keys(st, sp): return ((), st[:3], st, (species(sp)["base"], st[0]))
    def add(self, f, w=1.0):
        i = CATS.index(f["cat"])
        if i == 2 or f["bench"]:                           # if it could not switch, attack/status is not evidence against switching
            for t, key in zip(self.c, self.keys(f["st"], f["actor"])):
                (t if key == () else t[key])[i] += w
        if i < 2: self.mv[(species(f["actor"])["base"], f["what"])] += w
        self.n += w
    def cats(self, st, sp, can_switch=True, hist=None):
        """posterior mean and sd of each class. hist: what this Pokemon already did in this match (attack, status, switch counts,
        status moves in a row until now)"""
        t, p, *_ = st; prior = ROOT_PRIOR.copy(); N = 0
        for lvl, (tab, key) in enumerate(zip(self.c, self.keys(st, sp))):
            c = tab if key == () else tab.get(key, np.zeros(3)); k = self.k[lvl]
            if lvl == 1 and self.n == 0:                    # no data at all: nudge the guess by common sense
                prior = prior * np.exp([.3 * p, 0, .5 * t - .4 * p]); prior /= prior.sum()
            N = c.sum() + k; prior = (c + k * prior) / N
        if hist is not None: h = np.array(hist[:3], float); h[1] += self.kr * min(max(hist[3] - 1, 0), 4); prior = (self.kh * prior + h) / (self.kh + h.sum())
        if not can_switch: prior = prior * [1, 1, 0]; prior /= prior.sum()
        return prior, np.sqrt(prior * (1 - prior) / (N + 1))
    def moves(self, actor, foe, ah, fh, revealed=(), locked=None, last=None, st=None):
        """{category: {move: prob}}. st: the state, to use what we know about single attacks"""
        if locked: m = MOVES[tid(locked)]; return {("status" if m["cat"] == "Status" else "attack"): {m["name"]: 1.0}}
        ah, fh = max(1, round(ah / 5) * 5), max(1, round(fh / 5) * 5)
        bel = slot_belief(actor, revealed); dm = dict(_best(actor, foe, ah, fh, tuple(sorted(revealed)))[0]); b = species(actor)["base"]; out = {}
        for cat in ("attack", "status"):
            ms = [m for m in bel if (MOVES[tid(m)]["cat"] == "Status") == (cat == "status")]
            if not ms: continue
            q = np.array([bel[m] * np.exp(self.beta * min(1, dm.get(m, 0) / (fh / 100)) if cat == "attack" else 0) for m in ms]); q /= q.sum()
            c = np.array([self.mv.get((b, m), 0) * bel[m] for m in ms]); q = (c + self.km * q) / (c.sum() + self.km)
            if last in ms: q[ms.index(last)] *= np.exp(self.rho)          # habit and Choice items: repeats the last move
            if cat == "attack" and st is not None and self.A is not None: q = q * np.exp(self.senses(ms, actor, foe, ah, fh, revealed, last, st) @ self.A)
            out[cat] = dict(zip(ms, q / q.sum()))
        return out
    def senses(self, ms, actor, foe, ah, fh, revealed, last, st):
        ah, fh = max(1, round(ah / 5) * 5), max(1, round(fh / 5) * 5); dm = dict(_best(actor, foe, ah, fh, tuple(sorted(revealed)))[0]); fresh = st[3] == "entry" or st[3] == "switch" and not last
        return np.array([sense(m, dm.get(m), fh / 100, st[0], st[2], fresh, m in revealed) for m in ms])
    def switches(self, bench, foe, sit=None):
        if not bench: return {}
        if sit is not None and self.ws is not None: ns = list(sit["cand"]); return dict(zip(ns, R.soft(np.array([sit["cand"][n] for n in ns]) @ self.ws)))
        f = profile(foe)[0]; ns = list(bench); q = np.array([bench[n] * np.exp(self.beta_s * _duel(n, f.name)) for n in ns])
        return dict(zip(ns, q / q.sum()))
    def predict(self, actor, foe, ah=100, fh=100, prev="entry", revealed=(), foe_revealed=(), bench=None, locked=None, last=None, hist=None, seen=None, foe_last=None, hps=None, dead=(0, 0)):
        """seen: what `memory.Log.see` says about this match (None: ignore it); foe_last: the last move of the one it faces; hps: {bench: HP %} already shown"""
        bench = bench or {}; st = state(actor, foe, ah, fh, prev, revealed, foe_revealed); p, sd = self.cats(st, actor, bool(bench), hist)
        mv = self.moves(actor, foe, ah, fh, revealed, locked, last, st); p = p.copy()
        for i, c in enumerate(CATS[:2]):
            if c not in mv: p[i] = 0
        p /= p.sum(); sit = None
        if self.W is not None and seen is not None:
            sit = R.situation(sys.modules[__name__], st, actor, foe, ah, fh, tuple(revealed), tuple(foe_revealed), foe_last, bench, hps or {}, hist or (0, 0, 0, 0), seen, *dead)
        shield = sum(q for m, q in mv.get("status", {}).items() if tid(m) in R.PROTECT)
        if sit is not None:
            b = np.log(np.maximum([p[0], p[1] * (1 - shield), p[1] * shield, p[2]], 1e-9)); q = R.soft(b + np.append(R.vector(sit), 1.) @ self.W); q = q * (b > np.log(2e-9)); q /= q.sum()
            if shield and shield < 1: mv["status"] = {m: v * (q[2] / shield if tid(m) in R.PROTECT else q[1] / (1 - shield)) / max(q[1] + q[2], 1e-12) for m, v in mv["status"].items()}
            p = np.array([q[0], q[1] + q[2], q[3]])
        out = {(c, m): p[i] * q for i, c in enumerate(CATS[:2]) for m, q in mv.get(c, {}).items()}
        out.update({("switch", n): p[2] * q for n, q in self.switches(bench, foe, sit).items()})
        if self.H is not None:
            s = sum(v for (c, x), v in out.items() if c == "status" and tid(x) in HEAL)
            if 1e-6 < s < 1 - 1e-6:
                t = 1 / (1 + np.exp(-(np.log(s / (1 - s)) + heal_x(ah, st[0]) @ self.H))); out = {k: v * (t / s if k[0] == "status" and tid(k[1]) in HEAL else (1 - t) / (1 - s)) for k, v in out.items()}
                p = np.array([sum(v for (c, _), v in out.items() if c == k) for k in CATS])
        return dict(sorted(out.items(), key=lambda z: -z[1])), dict(zip(CATS, zip(p, sd))), st
    def logloss(self, F):
        """mean log-loss: class, move given class, switch target given switch"""
        L = self.losses(F); return [float(np.mean([v for _, v in x])) if x else float("nan") for x in L]
    def losses(self, F):
        """[(index in F, loss)] for each of the three parts"""
        L = [[], [], []]
        for j, f in enumerate(F):
            i = CATS.index(f["cat"])
            if f["bench"]: L[0].append((j, -np.log(self.cats(f["st"], f["actor"], True, f.get("hist"))[0][i])))
            if i < 2:
                L[1].append((j, -np.log(self.moves(f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], None, f.get("last")).get(f["cat"], {}).get(f["what"], 0) * .99 + .0005)))
            elif len(f["bench"]) > 1:
                s = self.switches(f["bench"], f["foe"]); b = species(f["what"])["base"]
                L[2].append((j, -np.log(max(sum(q for n, q in s.items() if species(n)["base"] == b), 1e-3))))
        return L
    def tune(self, val):
        """empirical Bayes: choose the shrinkage strengths that predict held-out battles best"""
        for lvl in (1, 2, 3):
            best = min((5., 20., 80., 300., 2000.), key=lambda k: self._try(lvl, k, val)); self.k = self.k[:lvl] + (best,) + self.k[lvl + 1:]
        for attr, grid, j in (("kh", (5., 10., 20., 40., 80., 1e9), 0), ("kr", (0., 1., 2., 4., 8., 16.), 0), ("kh", (5., 10., 20., 40., 80., 1e9), 0), ("beta", (0, 1, 2, 3, 4, 6, 8, 11), 1), ("km", (3., 10., 30., 100., 1000.), 1), ("rho", (-1, -.5, 0, .5, 1, 1.5, 2), 1), ("beta_s", (0, .5, 1, 2, 3), 2)):
            def ev(v): setattr(self, attr, v); x = self.logloss(val)[j]; return x if x == x else 0
            setattr(self, attr, min(grid, key=ev))
    def _try(self, lvl, k, val):
        self.k = self.k[:lvl] + (k,) + self.k[lvl + 1:]; return self.logloss(val)[0]

@lru_cache(maxsize=None)
def _duel(a, b):
    f = lambda n: infer_sets(_stat_name(n), 1)[0] if any(species(x)["base"] == species(n)["base"] for x in _names()) else profile(n)[0]
    return duel(f(a), f(b))
@lru_cache(maxsize=1)
def _names(): return tuple(stats()["pokemon"])

STRONG, STRONG_W = 1250, 4.0        # replays by better players (Showdown rating) count more: they are who you meet as you climb

def load_parsed(folder=None):
    out, bad = [], []
    for f in sorted((folder or DATA / "replays").glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        try: out.append((d.get("time", 0), d.get("weight", STRONG_W if (d.get("rating") or 0) >= STRONG else 1.0), parse_log(d["log"])))
        except (KeyError, IndexError, ValueError, TypeError) as e: bad.append(f"{f.name}: {e!r}")
    if bad: print(f"skipped {len(bad)} unreadable logs, e.g. {bad[0]}")
    out.sort(key=lambda z: z[0]); return out

def raw_logs(folder=None):
    """[(time, log)] oldest first"""
    D = [json.loads(f.read_text(encoding="utf-8")) for f in sorted((folder or DATA / "replays").glob("*.json"))]
    return sorted(((d.get("time", 0), d["log"]) for d in D if "log" in d), key=lambda z: z[0])

def features(parsed): return [(t, w, _with_history(p[0])) for t, w, p in parsed]

def remember(h, cat):
    """update one Pokemon's [attack, status, switch, status streak] after a decision"""
    h[CATS.index(cat)] += 1; h[3] = h[3] + 1 if cat == "status" else 0

def _with_history(recs):
    """decisions of one battle, each with what had happened before in it"""
    done, out, log, turns = defaultdict(lambda: [0, 0, 0, 0]), [], R.Log(), []
    for r in recs:                                          # both decisions of a turn see the same past
        if turns and turns[-1][0]["snap"] is r["snap"]: turns[-1].append(r)
        else: turns.append([r])
    for t, rs in enumerate(turns):
        new = []; log.turn = t
        for r in rs:
            f = featurise(r)
            if not f: continue
            o = "p2" if r["side"] == "p1" else "p1"; h = done[(r["side"], species(f["actor"])["base"])]; f["hist"] = tuple(h); f["seen"] = log.see(r["side"], o, f["actor"], f["foe"]); new.append((r["side"], f, h)); out.append(f)
        for side, f, h in new: remember(h, f["cat"]); log.add(side, f["actor"], f["foe"], R.kind(f["cat"], f["what"]))
    return out

def full(f):
    """everything the memory correction needs to know about one decision of a replay"""
    return R.situation(sys.modules[__name__], f["st"], f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], f["frev"], f["flast"], f["bench"], f["hps"], f["hist"], f["seen"], f["dead"], f["odead"])

def _split(m, f):
    """log-probabilities of the four classes from the tables alone"""
    p = m.cats(f["st"], f["actor"], bool(f["bench"]), f["hist"])[0]; mv = m.moves(f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], None, f.get("last")); p = p * [("attack" in mv), ("status" in mv), 1]; p = p / p.sum()
    s = sum(q for x, q in mv.get("status", {}).items() if tid(x) in R.PROTECT); return np.log(np.maximum([p[0], p[1] * (1 - s), p[1] * s, p[2]], 1e-9))

def teach(m, B, hold=.15):
    """fit the memory part on battles B = [(time, weight, decisions)], oldest first. Each half is corrected on top of tables that did not see it"""
    k = int((1 - hold) * len(B)); half = []
    for z in (0, 1):
        q = BattleModel(); q.k, q.beta, q.km, q.beta_s, q.rho, q.kh, q.kr = m.k, m.beta, m.km, m.beta_s, m.rho, m.kh, m.kr
        for g, (_, w, fs) in enumerate(B):
            if g % 2 != z:
                for f in fs: q.add(f, w)
        half.append(q)
    X, b, y, W, V, sw = [], [], [], [], [], []
    for g, (_, w, fs) in enumerate(B):
        for f in fs:
            if not f["bench"]: continue
            s = full(f); X.append(R.vector(s)); b.append(_split(half[g % 2], f)); y.append(R.kind(f["cat"], f["what"])); W.append(w); V.append(g >= k)
            if f["cat"] == "switch" and len(s["cand"]) > 1:
                t = [i for i, n in enumerate(s["cand"]) if species(n)["base"] == species(f["what"])["base"]]
                if t: sw.append((np.array(list(s["cand"].values())), t[0], w))
    if len(sw) < 200: return m                              # too little to learn from
    m.W = R.fit_class(np.array(X), np.array(b), np.array(y), np.array(W, float), np.array(V)); m.ws = R.fit_switch(sw); return m

def memory_loss(m, F, on=True):
    """[(index, loss)] of the four classes (attack, status, protect, switch) and of who comes in"""
    A, C = [], []
    for j, f in enumerate(F):
        if not f["bench"]: continue
        s = full(f); b = _split(m, f); p = R.soft(b + np.append(R.vector(s), 1.) @ m.W) if on else np.exp(b); A.append((j, -np.log(max(p[R.kind(f["cat"], f["what"])], 1e-6))))
        if f["cat"] == "switch" and len(f["bench"]) > 1:
            q = m.switches(f["bench"], f["foe"], s if on else None); C.append((j, -np.log(max(sum(v for n, v in q.items() if species(n)["base"] == species(f["what"])["base"]), 1e-3))))
    return A, C

def observations():
    p = DATA / "observations.jsonl"
    if not p.exists(): return []
    R = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    for r in R: r["st"] = tuple(r["st"])
    return R

def observe(f):
    with (DATA / "observations.jsonl").open("a", encoding="utf-8") as h: h.write(json.dumps(f) + "\n")
    m = load(); m.add(f, 3.0); save(m)

def _gain(base, model, battle, rng):
    """mean improvement in log-loss with a 95% interval, resampling whole battles"""
    d = defaultdict(list)
    for (j, x), (_, y) in zip(base, model): d[battle[j]].append(x - y)
    S = np.array([[sum(v), len(v)] for v in d.values()]); k = rng.integers(len(S), size=(1000, len(S))); b = S[k].sum(1); b = b[:, 0] / b[:, 1]
    return np.percentile(b, [2.5, 97.5])

def train(folder=None, verbose=True):
    """time-ordered split 70/15/15: tune on the middle, report on the newest, then refit on everything"""
    P = load_parsed(folder); n = len(P)
    if n < 20: raise SystemExit(f"Only {n} usable replays; need at least 20 (300+ recommended).")
    a, b = int(.7 * n), int(.85 * n); m = BattleModel()
    R = raw_logs(folder); upto = lambda i: learn_items([g for t, g in R if t <= P[i - 1][0]])
    from . import hidden; set_hidden(None); set_hidden(hidden.learn([g for _, g in R]))      # how often sets have the newest items: not something the test asks about
    set_seen(upto(a)); set_learned(learn_moves([p for *_, p in P[:a]])); B = features(P[:b])         # nothing from the newest battles is used here
    for _, w, fs in B[:a]:
        for f in fs: m.add(f, w)
    m.tune([f for *_, fs in B[a:b] for f in fs])
    set_seen(upto(b)); set_learned(learn_moves([p for *_, p in P[:b]])); B = features(P); k = (m.k, m.beta, m.km, m.beta_s, m.rho, m.kh, m.kr); m = BattleModel(); m.k, m.beta, m.km, m.beta_s, m.rho, m.kh, m.kr = k
    for _, w, fs in B[:b]:
        for f in fs: m.add(f, w)
    teach(m, B[:b]); test = [f for *_, fs in B[b:] for f in fs]; battle = [i for i, (*_, fs) in enumerate(B[b:]) for _ in fs]
    L = m.losses(test); g = (m.c[0] + 1) / (m.c[0].sum() + 3); cat = lambda f: CATS.index(f["cat"])
    L0 = [[(j, -np.log(g[cat(f)])) for j, f in enumerate(test) if f["bench"]]]
    learned = LEARNED; set_learned({}); base = BattleModel(); base.beta = base.beta_s = 0; L0 += base.losses(test)[1:]     # usage stats only
    known = _names(); new = lambda n: species(n)["name"] not in known
    out_old = np.mean([MOVES[tid(f["what"])]["name"] not in slot_belief(f["actor"], f["rev"]) for f in test if cat(f) < 2])
    set_learned(learned); out_new = np.mean([MOVES[tid(f["what"])]["name"] not in slot_belief(f["actor"], f["rev"]) for f in test if cat(f) < 2])
    mean = lambda x: float(np.mean([v for _, v in x])) if x else float("nan"); rng = np.random.default_rng(0)
    rep = dict(replays=n, test_decisions=len(test), model=[mean(x) for x in L], baseline=[mean(x) for x in L0], new_pokemon=float(np.mean([new(f["actor"]) for f in test])),
               moves_unknown_before=float(out_old), moves_unknown_now=float(out_new), settings=dict(kh=m.kh, kr=m.kr, k=m.k, beta=m.beta, km=m.km, rho=m.rho, beta_s=m.beta_s))
    top = {i for i, (_, w, _) in enumerate(B[b:]) if w > 1}; best = [mean([v for v in x if battle[v[0]] in top]) for x in L]; rep["strong"] = best
    if verbose:
        print(f"{n} battles; tested on the newest {len(test)} decisions (log-loss, lower is better)")
        for t, x, y in zip(("attack/status/switch", "which move", "which switch"), L, L0):
            if not x: continue
            lo, hi = _gain(y, x, battle, rng); print(f"  {t:22s} model {mean(x):.3f}   simple baseline {mean(y):.3f}   gain {mean(y) - mean(x):+.3f} (95%: {lo:+.3f} to {hi:+.3f})")
        hit = np.mean([max(((p, k) for d in m.moves(f["actor"], f["foe"], f["ah"], f["fh"], f["rev"], None, f["last"]).get(f["cat"], {}).items() for k, p in [d]), default=(0, ""))[1] == f["what"] for f in test if cat(f) < 2])
        print(f"  against stronger players ({len(top)} of the test battles): " + ", ".join(f"{t} {x:.3f}" for t, x in zip(("attack/status/switch", "which move", "which switch"), best)))
        print(f"  exact move is the top guess {100 * hit:.0f}% of the time (once we know it attacks or uses status)")
        print(f"  decisions by Pokemon missing from the usage stats: {100 * rep['new_pokemon']:.0f}%")
        print(f"  moves the model did not know were possible: {100 * out_old:.1f}% from usage stats alone, {100 * out_new:.1f}% after learning from replays")
        print(f"  settings {rep['settings']}")
    (A1, C1), (A0, C0) = memory_loss(m, test), memory_loss(m, test, False); rep["memory"] = [mean(A1), mean(A0), mean(C1), mean(C0)]
    if verbose:
        for t, x, y in (("+ memory: class", A1, A0), ("+ memory: who comes in", C1, C0)): lo, hi = _gain(y, x, battle, rng); print(f"  {t:22s} model {mean(x):.3f}   without it {mean(y):.3f}   gain {mean(y) - mean(x):+.3f} (95%: {lo:+.3f} to {hi:+.3f})")
    rows = heal_rows(m, test); half = [fit_heal([r for r in rows if battle[r[3]] % 2 != z]) for z in (0, 1)]      # on battles the model has not seen; tested on the other half of them
    if half[0] is not None and half[1] is not None:
        ll = lambda r, h: float(np.logaddexp(0, -(1 if r[2] else -1) * (r[1] + (r[0] @ h if h is not None else 0)))); Z1 = [(r[3], ll(r, half[battle[r[3]] % 2])) for r in rows]; Z0 = [(r[3], ll(r, None)) for r in rows]; rep["heal"] = [mean(Z1), mean(Z0)]
        if verbose: lo, hi = _gain(Z0, Z1, battle, rng); print(f"  {'+ HP: does it heal':22s} model {mean(Z1):.3f}   without it {mean(Z0):.3f}   gain {mean(Z0) - mean(Z1):+.3f} (95%: {lo:+.3f} to {hi:+.3f})")
    m.H = fit_heal(rows)
    rows = sense_rows(m, test); half = [fit_sense([r for r in rows if battle[r[3]] % 2 != z]) for z in (0, 1)]
    if half[0] is not None and half[1] is not None:
        ll = lambda r, w: float(-np.log(max(SOFT(r[1] + (r[0] @ w if w is not None else 0))[r[2]], 1e-9))); Z1 = [(r[3], ll(r, half[battle[r[3]] % 2])) for r in rows]; Z0 = [(r[3], ll(r, None)) for r in rows]; rep["sense"] = [mean(Z1), mean(Z0)]
        if verbose: lo, hi = _gain(Z0, Z1, battle, rng); print(f"  {'+ what it does: attack':22s} model {mean(Z1):.3f}   without it {mean(Z0):.3f}   gain {mean(Z0) - mean(Z1):+.3f} (95%: {lo:+.3f} to {hi:+.3f})")
    m.A = fit_sense(rows)
    if verbose and m.A is not None: print("  attacks used more or less than the tables say: " + ", ".join(f"{k} x{np.exp(w):.2f}" for k, w in zip(SENSE, m.A)))
    for _, w, fs in B[b:]:
        for f in fs: m.add(f, w)
    teach(m, B)
    obs = observations()
    for f in obs: m.add(f, f.get("w", 3.0))                            # turns you logged yourself count triple
    L = learn_moves([p for *_, p in P])
    for f in obs:                                          # moves met in our own matches stay possible
        if f["cat"] != "switch": L.setdefault(species(f["actor"])["name"], {}).setdefault(f["what"], .15)
    if m.W is not None: (DATA / "memory.json").write_text(json.dumps(dict(W=m.W.tolist(), ws=m.ws.tolist(), H=None if m.H is None else m.H.tolist(), A=None if m.A is None else m.A.tolist())), encoding="utf-8")
    (DATA / "hidden_items.json").write_text(json.dumps(hidden_ := SETS.HIDDEN or {}, ensure_ascii=False), encoding="utf-8")
    if verbose and hidden_.get("*"): print("  items missing from the usage stats, estimated from damage: " + ", ".join(f"{i} {100 * p:.0f}%" for i, p in hidden_["*"].items()))
    seen = upto(n); set_seen(seen); set_learned(L); save(m); (DATA / "seen_items.json").write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    if verbose and obs: print(f"plus {len(obs)} turns from your own matches")
    return m, rep

def save(m, path=None):
    d = dict(c0=m.c[0].tolist(), c=[[[list(k), v.tolist()] for k, v in t.items()] for t in m.c[1:]], mv=[[*k, v] for k, v in m.mv.items()],
             n=m.n, W=None if m.W is None else m.W.tolist(), ws=None if m.ws is None else m.ws.tolist(), H=None if m.H is None else m.H.tolist(), A=None if m.A is None else m.A.tolist(), k=m.k, beta=m.beta, km=m.km, beta_s=m.beta_s, rho=m.rho, kh=m.kh, kr=m.kr, learned=LEARNED or {})
    (path or DATA / "battle_model.json").write_text(json.dumps(d), encoding="utf-8")

def load(path=None):
    p = path or DATA / "battle_model.json"; m = BattleModel()
    if not p.exists(): return m
    d = json.loads(p.read_text(encoding="utf-8")); m.c[0] = np.array(d["c0"])
    for t, rows in zip(m.c[1:], d["c"]):
        for k, v in rows: t[tuple(k)] = np.array(v)
    for s, mv, v in d["mv"]: m.mv[(s, mv)] = v
    m.n, m.k, m.beta, m.km, m.beta_s = d["n"], tuple(d["k"]), d["beta"], d["km"], d["beta_s"]
    m.rho = d.get("rho", 0.0); m.kh, m.kr = d.get("kh", 1e9), d.get("kr", 0.0)
    if not d.get("W") and path is None and (DATA / "memory.json").exists(): d.update(json.loads((DATA / "memory.json").read_text(encoding="utf-8")))      # saved by a version that did not know the memory part
    if d.get("W") and np.shape(d["W"])[1] == 4: m.W, m.ws = np.array(d["W"]), np.array(d["ws"])
    if d.get("H"): m.H = np.array(d["H"])
    if d.get("A") and len(d["A"]) == len(SENSE): m.A = np.array(d["A"])
    return m

# ---------------------------------------------------------------- what should we do?
STATUS_VALUE = {"willowisp": .2, "thunderwave": .2, "toxic": .2, "yawn": .2, "spore": .35, "sleeppowder": .3, "hypnosis": .2, "stealthrock": .18, "spikes": .12,
                "toxicspikes": .1, "stickyweb": .15, "encore": .12, "leechseed": .15, "trickroom": .1, "taunt": .08}

def advise(me, opp_probs, foe, mh=100, fh=100, bench=()):
    """one-turn lookahead against the predicted action distribution. me: Mon (our real set); bench: [(Mon, hp%)]"""
    foe_m = profile(foe)[0]; mh, fh = mh / 100, fh / 100
    def ev(x, hx, y, hy):
        if hx <= 0 and hy <= 0: return 0.
        if hx <= 0: return -.6 - hy
        if hy <= 0: return .6 + hx
        return hx - hy + .5 * duel(x, y)
    def hit(a, d, mv, ha, hd): return dict((t[0], t[1]) for t in move_table(Mon(a.name, a.item, a.ability, (mv,), a.spread), d, field_weather(a, d), max(ha, .01), max(hd, .01))).get(mv, 0.)
    def outcome(mine, theirs):
        x, hx, y, hy, bonus = me, mh, foe_m, fh, 0.; kind, what = mine; ok, ow = theirs
        if ok == "switch": y = profile(ow if species(ow)["mega"] else _safe(ow))[0]; hy = 1.
        if kind == "switch": x, hx = what
        acts = []
        if kind == "move": m = MOVES[tid(what)]; acts.append((priority(x, m, hx), speed(x), 0, what))
        if ok != "switch": m = MOVES[tid(ow)]; acts.append((priority(y, m, hy), speed(y), 1, ow))
        for _, _, who, mv in sorted(acts, key=lambda q: (-q[0], -q[1])):
            if hx <= 0 or hy <= 0: break
            m = MOVES[tid(mv)]; sg = 1 if who == 0 else -1
            if m["cat"] == "Status":
                if m["heal"]: 
                    h = m["heal"][0] / m["heal"][1]
                    if who == 0: hx = min(1, hx + h)
                    else: hy = min(1, hy + h)
                elif m["boosts"] and m["target"] == "self": bonus += sg * .2
                else: bonus += sg * STATUS_VALUE.get(tid(mv), .05) * m["acc"] / 100
            elif who == 0: hy -= hit(x, y, mv, hx, hy)
            else: hx -= hit(y, x, mv, hy, hx)
        return ev(x, hx, y, hy) + bonus
    opts = [("move", m) for m in me.moves] + [("switch", (b, h / 100)) for b, h in bench if h > 0]
    res = [(sum(p * outcome(o, a) for a, p in opp_probs.items()), o) for o in opts]
    return [(v, k, w if k == "move" else w[0].name) for v, (k, w) in sorted(res, key=lambda z: -z[0])]

def _safe(n):
    try: return _stat_name(n)
    except SystemExit: return n
