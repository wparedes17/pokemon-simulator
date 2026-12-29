"""Doubles team building (bring 6, pick 4)."""
import random
from itertools import combinations
import numpy as np
from .team_builder import Meta, _stat_name, save_team, load_team, export
from .engine import duel
from .doubles import State, U, threat, spd, playout, enter, start
from .sets import infer_sets

ROLE = {"Fake Out": .12, "Tailwind": .12, "Trick Room": .08, "Follow Me": .12, "Rage Powder": .12, "Helping Hand": .05, "Parting Shot": .06, "Wide Guard": .05, "Encore": .05}
def exchange(a, b):
    """one-on-one trade inside a double battle, support value included: roughly [-1, 1]"""
    S = State(); x, y = U(a), U(b); enter(S, 0, 0, x); enter(S, 1, 0, y); p, q = min(1, threat(S, x, 0, y)), min(1, threat(S, y, 1, x))
    r = lambda m: sum(ROLE.get(k, 0) for k in m.moves) + (.1 if m.ability == "Intimidate" else 0)
    return float(np.clip(.7 * (p - q) + (.15 if spd(S, x, 0) > spd(S, y, 1) else -.15) * (p > .4 or q > .4) + r(a) - r(b), -1, 1))

class DoublesMeta(Meta):
    K = 4; PICKS = np.array(list(combinations(range(6), 4)))
    pair = staticmethod(exchange); W_POP, W_SYN = .06, .08

    def static(self, team, opp):
        """payoff of our 15 picks against their 15"""
        M = np.array([[self.pair(a, b) for b in opp] for a in team]); P = np.array([[.5 * M[np.ix_(a, b)].max(0).mean() + .5 * M[np.ix_(a, b)].min(1).mean() for b in self.PICKS] for a in self.PICKS])
        for k, p in enumerate(self.PICKS):
            if not self._ok(team, p): P[k] = -2
            if not self._ok(opp, p): P[:, k] = 2
        return P

    def field_test(self, team, games=60, seed=1):
        """win rate in fast playouts against sampled opposing teams"""
        rng = random.Random(seed); w = 0.
        for g in range(games):
            opp = [self.opp[i] for i in self.teams[g % len(self.teams)]]; P = _static(self, tuple(team), tuple(opp))
            mine = [team[i] for i in self.PICKS[int(np.argmax(np.where(P > 1.9, 0, P).mean(1)))]]; his = [opp[i] for i in self.PICKS[int(np.argmin(np.where(P < -1.9, 0, P).mean(0)))]]
            w += playout(lead_guess(mine), lead_guess(his), rng)
        return w / games

    def build(self, must=(), ban=(), restarts=4, verbose=True, finalists=24):
        t0 = super().build(must, ban, restarts, False); pool = {tuple(sorted(t)): t for _, t in self.found}; need = {m.lower() for m in must}
        first = {m.name: i for i, m in reversed(list(enumerate(self.cands)))}                 # add realistic meta teams as finalists
        banned = {b.lower() for b in ban}
        for t in self.teams:
            q = [first[self.opp[i].name] for i in t]; nm = {self.cands[i].name.lower() for i in q}
            if self.legal(q) and need <= nm and not nm & banned: pool.setdefault(tuple(sorted(q)), q)
        ranked = sorted(pool.values(), key=lambda t: -self.score(t, 40)); keep = [t for _, t in self.found] + ranked[:finalists]; seen = {}
        for t in keep: seen[tuple(sorted(t))] = t
        rows = sorted(((self.field_test([self.cands[i] for i in t], 60), t) for t in seen.values()), key=lambda q: -q[0])[:6]
        rows = sorted(((self.field_test([self.cands[i] for i in t], 400, 7), t) for _, t in rows), key=lambda q: -q[0])
        best_w, best = rows[0]
        improved = True
        while improved:                                                        # polish the winner one slot at a time, by playouts
            improved = False
            for s in range(6):
                if self.cands[best[s]].name.lower() in need: continue
                alts = [best[:s] + [i] + best[s + 1:] for i, m in enumerate(self.cands) if i not in best and m.name.lower() not in banned]
                alts = sorted((q for q in alts if self.legal(q)), key=lambda q: -self.score(q, 30))[:10]
                r = max(((self.field_test([self.cands[i] for i in q], 150, 7), q) for q in alts), default=(0, None), key=lambda q: q[0])
                if r[0] > best_w - .02:
                    w = self.field_test([self.cands[i] for i in r[1]], 400, 7)
                    if w > best_w + .015: best_w, best, improved = w, r[1], True
            if verbose: print(f"  {100 * best_w:.0f}% in quick playouts: " + ", ".join(self.cands[i].name for i in best))
        return best

_SC = {}
def _static(meta, team, opp):
    k = (team, opp)
    if k not in _SC: _SC[k] = meta.static(team, opp)
    return _SC[k]

def lead_guess(four):
    """order four Pokemon with a sensible pair in front: speed control / Fake Out / redirection next to an attacker"""
    f = lambda m: any(x in m.moves for x in ("Fake Out", "Tailwind", "Trick Room", "Follow Me", "Rage Powder")) or m.ability in ("Intimidate", "Drizzle", "Drought", "Sand Stream", "Snow Warning")
    s = sorted(four, key=lambda m: not f(m)); return [s[0], s[-1]] + s[1:-1]

def choose_four(team, opp, rng=None, effects=None, games=36):
    """[(share, [lead, lead, back, back])] against the six in preview. Static game first, then playouts pick the leads"""
    rng = rng or random.Random(0); M = DoublesMeta.__new__(DoublesMeta); M.cands = team; best, _ = M.best_picks(list(range(6)), opp, effects); by = {m.name: m for m in team}
    foes = []
    for n in opp:
        try: foes.append(infer_sets(_stat_name(n), 1)[0])
        except SystemExit:
            from .battle_model import profile
            foes.append(profile(n)[0])
    P = M.static(team, foes); ph = np.exp(-6 * (np.where(P < -1.9, 0, P).mean(0))); ph *= [M._ok(foes, p) for p in M.PICKS]; ph /= ph.sum()
    his = [lead_guess([foes[i] for i in M.PICKS[k]]) for k in rng.choices(range(len(ph)), ph, k=games)]; opts = []
    for sh, four in best:
        if sh < .05 and opts: continue
        for a in combinations(four, 2): opts.append([by[n] for n in list(a) + [x for x in four if x not in a]])
    res = sorted(((np.mean([playout(o, h, rng) for h in his]), [m.name for m in o]) for o in opts), key=lambda q: -q[0]); return [(float(v), o) for v, o in res]
