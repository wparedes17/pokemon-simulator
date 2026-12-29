"""What has happened in this match changes what they do next: a small correction on top of the opponent model.

Classes: attack | status | protect | switch. The base model gives log-probabilities b; a multinomial logit adds what we remember:
    P(class) ~ exp(b + W x)        x = threats, who resists the obvious move, the last actions of both sides, and above all
                                       what this Pokemon did the last times it faced the same one of ours
Who comes in is a conditional logit over their bench: P(n) ~ P(n was picked)^a * exp(w . z_n), where z_n says how much our most obvious
move, our best move and our last move hurt n, how it does 1v1, its HP, and whether we have seen it.
Everything here is fitted on replays by `battle_model.train`.
"""
from collections import defaultdict
import numpy as np
from .dex import MOVES, SPECIES, species, tid

KINDS = ("attack", "status", "protect", "switch"); PRI = (1.1, .4, .1, .3); PREV = ("entry", "attack", "status", "switch")
PROTECT = {"protect", "detect", "spikyshield", "kingsshield", "banefulbunker", "silktrap", "burningbulwark", "obstruct"}
kind = lambda cat, what: 3 if cat == "switch" else 0 if cat == "attack" else 2 if tid(what) in PROTECT else 1

class Log:
    """memory of one match, for both sides ('p1'/'p2' in replays, 'me'/'foe' in ours)"""
    def __init__(self): self.lag = defaultdict(list); self.team = defaultdict(lambda: [0, 0, 0, 0]); self.face = defaultdict(list); self.turn = 0
    def __iter__(self): return iter([str(sorted((str(k), v) for k, v in d.items() if v)) for d in (self.lag, self.team, self.face)] + [str(self.turn)])      # so that two memories can be compared
    def copy(self):
        q = Log(); q.turn = self.turn
        for k, v in self.lag.items(): q.lag[k] = v[-3:]
        for k, v in self.team.items(): q.team[k] = list(v)
        for k, v in self.face.items(): q.face[k] = list(v)
        return q
    def add(self, side, actor, foe, k): self.lag[side] = (self.lag[side] + [k])[-3:]; self.team[side][k] += 1; self.face[side, species(actor)["base"], species(foe)["base"]].append(k)
    def see(self, side, other, actor, foe): return dict(lag=tuple(self.lag[side][-3:]), foelag=tuple(self.lag[other][-3:]), team=tuple(self.team[side]), foeteam=tuple(self.team[other]), face=tuple(self.face[side, species(actor)["base"], species(foe)["base"]]), turn=self.turn)

r5 = lambda x: max(5, int(round(x / 5) * 5))

def candidates(B, actor, foe, ah, fh, foe_rev, foe_last, bench, hps):
    """{name: z} for everybody who could come in, against our `foe`"""
    rv = tuple(sorted(foe_rev)); tab = B._best(foe, actor, r5(fh), r5(ah), rv)[0]; bel = B.slot_belief(foe, foe_rev); me = B.profile(foe)[0].name; out = {}
    ob = max(tab, key=lambda z: bel.get(z[0], 0) * min(1., z[1] / (ah / 100)), default=(None, 0))[0]      # the move everybody expects from us
    last = foe_last if foe_last and MOVES[tid(foe_last)]["cat"] != "Status" else None
    for n, p in bench.items():
        h = max(1., hps.get(n, 100.)); t, mx = B._best(foe, n, r5(fh), r5(h), rv); t = dict(t); h /= 100
        a, b, c = min(1., mx / h), min(1., (t.get(ob, 0) if ob else 0) / h), (min(1., t.get(last, 0) / h) if last else None)
        back = min(1., B._best(n, foe, r5(100 * h), r5(fh), ())[1] / (fh / 100))
        out[n] = (np.log(max(p, 1e-3)), B._duel(n, me), a, b, float(b <= .01), c or 0., float(c is not None and c <= .01), back, h, float(n in hps))
    return out

def vector(f):
    """x for the class correction"""
    oh = lambda i, n: [float(i == k) for k in range(n)]; share = lambda T: [(T[k] + PRI[k]) / (sum(T) + 1.9) for k in range(4)]
    c = list(f["cand"].values()); p = [np.exp(z[0]) for z in c] or [0.]; t, w = f["thr"], f["pow"]
    r = [t, min(t, 1), w, min(w, 1), f["ah"] / 100, f["fh"] / 100, f["mduel"], max((q * (1 - z[3]) for q, z in zip(p, c)), default=0), max((q * (1 - z[2]) for q, z in zip(p, c)), default=0),
         max((q * z[1] for q, z in zip(p, c)), default=0) - f["mduel"], sum(p), f["pprot"], f["dead"], f["odead"], f["st"][2], float(f["turn"] == 0)] + oh(PREV.index(f["st"][3]), 4)
    for L in (f["lag"], f["foelag"]):
        for z in (-1,) * (3 - len(L)) + tuple(L): r += oh(z, 4)
    for T in (f["team"], f["foeteam"]): r += share(T) + [min(sum(T), 15) / 15]
    F = f["face"]; r += share([F.count(k) for k in range(4)]) + [min(len(F), 6) / 6] + oh(F[-1] if F else -1, 4)
    h = f["hist"]; r += [min(h[k], 8) / 8 for k in range(4)] + [len(f["frev"]) / 4, len(f["rev"]) / 4, min(f["turn"], 25) / 25]
    return r

def situation(B, st, actor, foe, ah, fh, rev, foe_rev, foe_last, bench, hps, hist, seen, dead, odead):
    q = lambda x: max(1, int(round(x / 5) * 5) or 1)
    return dict(st=st, ah=ah, fh=fh, rev=rev, frev=foe_rev, hist=hist, dead=dead, odead=odead, **seen, thr=min(2., B._best(foe, actor, q(fh), q(ah), tuple(sorted(foe_rev)))[1] / (ah / 100)),
                pow=min(2., B._best(actor, foe, q(ah), q(fh), tuple(sorted(rev)))[1] / (fh / 100)), pprot=sum(p for m, p in B.slot_belief(actor, rev).items() if tid(m) in PROTECT),
                mduel=B._duel(actor, B.profile(foe)[0].name), cand=candidates(B, actor, foe, ah, fh, foe_rev, foe_last, bench, hps))

def soft(z): z = z - z.max(-1, keepdims=True); e = np.exp(z); return e / e.sum(-1, keepdims=True)

def fit_class(X, base, y, w, val, seed=0, l2=1e-4, epochs=40):
    """Adam with early stopping on `val` (boolean mask); returns raw-scale weights (d+1, 4)"""
    tr = ~val; mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-6; Z = np.hstack([(X - mu) / sd, np.ones((len(X), 1))]); W = np.zeros((Z.shape[1], 4)); m = np.zeros_like(W); v = np.zeros_like(W); t = 0; best = (9e9, W); bad = 0
    rng = np.random.default_rng(seed); ix = np.where(tr)[0]; wn = w / w[tr].mean()
    for _ in range(epochs):
        for i in np.array_split(rng.permutation(ix), max(1, len(ix) // 512)):
            e = soft(base[i] + Z[i] @ W); e[np.arange(len(i)), y[i]] -= 1; g = Z[i].T @ (e * wn[i][:, None]) / len(i) + l2 * W
            t += 1; m = .9 * m + .1 * g; v = .999 * v + .001 * g * g; W = W - .001 * m / (1 - .9 ** t) / (np.sqrt(v / (1 - .999 ** t)) + 1e-8)
        l = -np.log(soft(base[val] + Z[val] @ W)[np.arange(val.sum()), y[val]] + 1e-12).mean()
        if l < best[0] - 1e-5: best = (l, W); bad = 0
        else:
            bad += 1
            if bad >= 4: break
    W = best[1]; R = np.vstack([W[:-1] / sd[:, None], W[-1:] - (mu / sd) @ W[:-1]]); return R

def fit_switch(rows, steps=12):
    """rows: [(matrix of z, index of who came in, weight)] -> weights, by Newton's method"""
    d = rows[0][0].shape[1]; prior = np.zeros(d); prior[0] = 1; th = prior.copy()
    for _ in range(steps):
        g = -(th - prior); H = np.eye(d)
        for Z, t, w in rows: p = soft(Z @ th); m = p @ Z; g = g + w * (Z[t] - m); H = H + w * ((Z * p[:, None]).T @ Z - np.outer(m, m))
        th = th + np.linalg.solve(H, g)
    return th
