"""STEP 2 - build a team of 6 for bring-6-pick-3 Singles.

1. infer one set per meta Pokemon            (sets.py)
2. 1v1 score for every pair                  (engine.duel)
3. sample realistic opposing teams from usage x teammate lift
4. for each opposing team, solve the pick-3 game (20 x 20 choices, zero-sum) -> its value for us
5. local search over teams, maximising mean value + a worst-case term + a small 'proven in the meta' prior
"""
import json
from itertools import combinations
import numpy as np
from .dex import DATA, tid, species
from .engine import duel, Mon
from .sets import stats, usage, infer_sets, load_pool

PICKS = np.array(list(combinations(range(6), 3)))

class Meta:
    K = 3; MIX = .486; PICKS = PICKS; W_POP, W_SYN = .02, .03
    pair = staticmethod(duel)
    def __init__(self, top=60, n_teams=250, seed=0, facing=None, prior_teams=40, sets=2):
        self.rng = np.random.default_rng(seed)
        self.opp = load_pool(top, 1)                          # what we face: most likely set
        self.cands = load_pool(top, sets)                     # what we may use: up to `sets` variants
        self.names = [m.name for m in self.opp]; self.ix = {n: i for i, n in enumerate(self.names)}
        u = np.array([m.usage for m in self.opp])
        if facing:                                            # {name: times faced}, '_n': number of opposing teams
            n = facing.get("_n", 0); c = np.array([facing.get(x, 0) for x in self.names], float)
            u = (prior_teams * u + c) / (prior_teams + n)     # posterior usage: ladder prior + what you really meet
        self.u = u
        self.M = np.array([[self.pair(a, b) for b in self.opp] for a in self.cands])
        self.lift = self._lift()
        self.teams = np.array([self._sample() for _ in range(n_teams)])
        self.opp_ok = np.array([[self._ok(self.opp, t[list(p)]) for p in self.PICKS] for t in self.teams])

    def _lift(self):
        """how much more often than chance two Pokemon share a team, clipped and symmetrised"""
        n = len(self.names); L = np.ones((n, n)); S = stats()["pokemon"]; u = usage()
        for i, a in enumerate(self.names):
            for b, p in S[a]["teammates"].items():
                if b in self.ix and u[b] > 0: L[i, self.ix[b]] = np.clip(p / u[b], .2, 4)
        return np.sqrt(L * L.T)

    @staticmethod
    def _ok(mons, idx):                                       # only one Mega Evolution per battle
        return sum(mons[i].mega for i in idx) <= 1

    def _sample(self):
        t = []
        while len(t) < 6:
            w = self.u.copy()
            for i in t: w *= self.lift[i] ** .5
            used = {self.opp[i].base for i in t}; megas = sum(self.opp[i].mega for i in t)
            w *= [m.base not in used and not (m.mega and megas >= 2) for m in self.opp]
            t.append(self.rng.choice(len(w), p=w / w.sum()))
        return np.array(t)

    def values(self, team, iters=120, M=None):
        """value of the pick-3 game against every sampled team; also the picks' average use"""
        M = self.M if M is None else M
        sub = M[np.asarray(team)][:, self.teams].transpose(1, 0, 2)                 # T,6,6
        A = sub[:, self.PICKS][:, :, :, self.PICKS]; n = len(self.PICKS)          # T,20,3,20,3 in singles
        # mean of "our best answer to each of theirs" and "their best answer to each of ours"
        P = .5 * A.max(2).mean(-1) + .5 * A.min(-1).mean(2)                        # T,20,20
        ok = np.array([self._ok(self.cands, [team[i] for i in p]) for p in self.PICKS])
        P = np.where(ok[None, :, None], P, -2); P = np.where(self.opp_ok[:, None, :], P, 2)
        T = len(P); lx = np.zeros((T, n)); ly = np.zeros((T, n)); ax = np.zeros((T, n)); ay = np.zeros((T, n)); eta = .35
        for _ in range(iters):                                                     # multiplicative weights -> Nash
            x = np.exp(lx - lx.max(1, keepdims=True)); x /= x.sum(1, keepdims=True)
            y = np.exp(ly - ly.max(1, keepdims=True)); y /= y.sum(1, keepdims=True)
            ax += x; ay += y
            lx += eta * np.einsum("tij,tj->ti", P, y); ly -= eta * np.einsum("tij,ti->tj", P, x)
        ax /= iters; ay /= iters
        lo = np.einsum("tij,ti->tj", P, ax).min(1); hi = np.einsum("tij,tj->ti", P, ay).max(1)
        return (lo + hi) / 2, ax

    def score(self, team, iters=60):
        v, _ = self.values(team, iters)
        worst = np.sort(v)[: max(1, len(v) // 5)].mean()
        pop = np.mean([np.log(max(self.cands[i].usage, .002)) for i in team])
        syn = np.mean([np.log(self.lift[self.ix[self.cands[a].name], self.ix[self.cands[b].name]]) for a, b in combinations(team, 2)])
        return .7 * v.mean() + .3 * worst + self.W_POP * pop + self.W_SYN * syn

    def legal(self, team):
        ms = [self.cands[i] for i in team]
        items = [m.item for m in ms if m.item]
        return len({m.base for m in ms}) == len(ms) and len(set(items)) == len(items) and sum(m.mega for m in ms) <= 2

    def find(self, name, item=None):
        return [i for i, m in enumerate(self.cands) if tid(m.name) == tid(name) and (not item or tid(m.item) == tid(item))]

    def build(self, must=(), ban=(), restarts=4, verbose=True):
        ban = {tid(b) for b in ban}; fixed_names = [species(m)["name"] for m in must]
        opts = [i for i, m in enumerate(self.cands) if tid(m.name) not in ban and tid(m.base) not in ban]
        for f in fixed_names:
            if not self.find(f): raise SystemExit(f"{f} is outside the pool; raise --top")
        best = (-9, None); T = self.teams; self.found = []
        for r in range(restarts):
            for _ in range(5000):
                t = [int(self.rng.choice(self.find(f))) for f in fixed_names]
                p = np.array([self.cands[i].usage for i in opts]); p /= p.sum()
                t += [int(i) for i in self.rng.choice(opts, 6 - len(t), replace=False, p=p)]
                if self.legal(t): break
            else: raise SystemExit("Those Pokemon cannot be on one legal team.")
            self.teams, full = T[:80], self.opp_ok; self.opp_ok = full[:80]        # cheap score while searching
            cur = self.score(t, 40); improved = True
            while improved:
                improved = False
                for s in self.rng.permutation(6):
                    alts = self.find(fixed_names[s]) if s < len(fixed_names) else opts
                    res = [(self.score(q, 40), q) for i in alts for q in [t[:s] + [i] + t[s + 1:]] if i != t[s] and self.legal(q)]
                    if res:
                        sc, q = max(res, key=lambda z: z[0])
                        if sc > cur + 1e-4: cur, t, improved = sc, q, True
            self.teams, self.opp_ok = T, full
            fs = self.score(t, 120)
            if verbose: print(f"  search {r + 1}/{restarts}: {fs:+.3f}  " + ", ".join(self.cands[i].name for i in t))
            self.found.append((fs, t))
            if fs > best[0]: best = (fs, t)
        return best[1]

    def report(self, team):
        v, x = self.values(team, 200); ok = 1.0 / 6
        use = np.zeros(6)
        for k, p in enumerate(self.PICKS): use[list(p)] += x[:, k].mean()
        one = self.M[np.asarray(team)]; top = np.argsort(-self.u)[:30]
        threats = sorted(((np.sort(one[:, j])[-2:].mean(), self.names[j]) for j in top))[:5]
        return {"mean_value": float(v.mean()), "favourable": float((v > 0).mean()), "pick_rate": [float(z) for z in use],
                "threats": [(n, round(float(s), 2)) for s, n in threats]}

    def best_picks(self, team, opp_names, effects=None):
        """pick 3 against a team you see in preview"""
        from .battle_model import profile
        opp = []
        for n in opp_names:
            try: opp.append(infer_sets(_stat_name(n), 1)[0])
            except SystemExit as e: print(f"note: {e} Using a generic set."); opp.append(profile(n)[0])
        M = np.array([[self.pair(self.cands[i], o) for o in opp] for i in team]); n = len(self.PICKS)
        P = np.array([[self.MIX * M[np.ix_(a, b)].max(0).mean() + (1 - self.MIX) * M[np.ix_(a, b)].min(1).mean() for b in combinations(range(len(opp)), self.K)] for a in self.PICKS])
        if effects:                                           # learned from our own results
            P += np.array([sum(effects["w"].get(self.cands[team[i]].name, 0) for i in p) for p in self.PICKS])[:, None]
            P -= np.array([sum(effects["u"].get(o_.base, 0) for o_ in (opp[i] for i in b)) for b in combinations(range(len(opp)), self.K)])[None, :]
        for k, p in enumerate(self.PICKS):
            if not self._ok(self.cands, [team[i] for i in p]): P[k] = -2
        lx, ly, ax = np.zeros(n), np.zeros(P.shape[1]), np.zeros(n)
        for _ in range(2000):
            x = np.exp(lx - lx.max()); x /= x.sum(); y = np.exp(ly - ly.max()); y /= y.sum(); ax += x; lx += .1 * P @ y; ly -= .1 * x @ P
        ax /= ax.sum(); return [(float(ax[k]), [self.cands[team[i]].name for i in self.PICKS[k]]) for k in np.argsort(-ax)[:3]], M

def _stat_name(name):
    """preview shows the base form: use its most used version (e.g. Salamence -> Salamence-Mega)"""
    S = stats()["pokemon"]; sp = species(name); same = [n for n in S if species(n)["base"] == sp["base"]]
    if sp["name"] in S and sp["mega"]: return sp["name"]
    # regional / cosmetic formes are different Pokemon: keep them unless only the base name was given
    same = [n for n in same if species(n)["mega"] or n == sp["name"]] or same
    if not same: raise SystemExit(f"No usage data for {name} in this season's stats.")
    return max(same, key=lambda n: S[n]["usage"]["weighted"])

def export(mons):
    """Showdown import text; stat points go in the EVs line"""
    out = []; lab = ("HP", "Atk", "Def", "SpA", "SpD", "Spe")
    for m in mons:
        ab = m.ability
        if m.mega: ab = species(m.sp["from"])["abilities"][0]
        ev = " / ".join(f"{v} {l}" for v, l in zip(m.pts, lab) if v)
        n = m.sp["from"] if m.mega else m.name
        out.append(f"{n} @ {m.item}\nAbility: {ab}\nLevel: 50\nEVs: {ev}\n{m.nature} Nature\n" + "\n".join(f"- {x}" for x in m.moves))
    return "\n\n".join(out) + "\n"

def save_team(mons, path=None):
    d = [dict(name=m.name, item=m.item, ability=m.ability, moves=list(m.moves), spread=m.spread) for m in mons]
    (path or DATA / "team.json").write_text(json.dumps(d, indent=1), encoding="utf-8")

def load_team(path=None):
    p = path or DATA / "team.json"
    if not p.exists(): raise SystemExit("No team yet. Run: python -m champs build")
    return [Mon(d["name"], d["item"], d["ability"], d["moves"], d["spread"], usage().get(d["name"], 0)) for d in json.loads(p.read_text(encoding="utf-8"))]
