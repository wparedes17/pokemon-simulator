"""How much damage an opposing Pokemon really takes and does, learned from the HP you type.

We assume its most common set. Every clean hit says how far off that is: real damage / expected damage. The prior over that ratio comes from the
spreads and items people use (usage stats), with some room for sets nobody lists; Bayes' rule does the rest. A hit has a random roll (85-100%)
and may be a critical hit, so one hit moves the estimate only part of the way.
"""
from functools import lru_cache
import numpy as np
from .dex import NATURES, tid
from .engine import Mon
from .sets import stats, item_odds

G = np.linspace(np.log(.35), np.log(1.9), 80); ROLL, WIDE, LIST = .055, .25, .8; PHYS = {"phys": 0, "spec": 1}
_n = lambda d, s: np.exp(-.5 * (d / s) ** 2) / s

@lru_cache(maxsize=None)
def _stats(m, spread): q = Mon(m.name, m.item, m.ability, m.moves, spread, m.usage) if spread != m.spread else m; return q.stats

@lru_cache(maxsize=None)
def prior(m, side, kind, known=False):
    """p over the grid G of log(real / expected). side: 'takes' or 'does'; kind: 'phys' or 'spec'; known: its item is a fact"""
    sp = stats()["pokemon"].get(m.name, {}).get("spreads", {}); t = sum(sp.values()); s0 = m.stats; p = np.zeros(len(G)); it = tid(m.item or "")
    k = {"takes": ("def", "spd"), "does": ("atk", "spa")}[side][PHYS[kind]]; odds = {} if known or m.mega else {tid(i): q for i, q in item_odds(m.name).items()}
    mult = {"assaultvest": 1 / 1.5} if (side, kind) == ("takes", "spec") else {"choiceband" if kind == "phys" else "choicespecs": 1.5, "lifeorb": 1.3} if side == "does" else {}
    items = [(mult.get(i, 1.) / mult.get(it, 1.), q) for i, q in odds.items() if i in mult and i != it]; rest = max(0., 1 - sum(q for _, q in items)); items.append((1., rest))
    for s, w in sp.items():
        z = _stats(m, s); r = s0["hp"] * s0[k] / (z["hp"] * z[k]) if side == "takes" else z[k] / s0[k]
        for f, q in items:
            if q > 0: p += w / t * q * _n(G - np.log(r * f), .03)
    p = p / p.sum() if p.sum() > 0 else p; wide = _n(G, WIDE); p = LIST * p + (1 - LIST) * wide / wide.sum(); return p / p.sum()

@lru_cache(maxsize=20000)
def factor(m, side, kind, seen, known=False):
    """estimate of real / expected after the hits `seen` = (ratio, ...); 1 without any"""
    if not seen: return 1.
    p = prior(m, side, kind, known).copy()
    for q in seen:
        if isinstance(q, tuple):                                        # it knocked out: the real damage was at least this
            d = (G - np.log(min(max(q[1], .2), 3.))) / ROLL; p *= .93 / (1 + np.exp(-1.7 * d)) + .04 / (1 + np.exp(-1.7 * (d + np.log(1.5) / ROLL))) + .03 * .8; continue
        d = np.log(min(max(q, .2), 3.)) - G; p *= .93 * _n(d, ROLL) + .04 * _n(d - np.log(1.5), ROLL) + .03 * .8
    return float(np.exp(p @ G / p.sum()))

def adjust(base, m, ev, known=False):
    """{bp, bs, op, os: % to add to the damage} for the set m we use now; the hits were compared with the set `base`"""
    out = {}
    for name, k in KEYS.items():
        side, kind = name.split(); q = ev.get(name)
        if not q: continue
        f = factor(base, side, kind, tuple(q), known); a, b = base.stats, m.stats; s = {"takes": ("def", "spd"), "does": ("atk", "spa")}[side][PHYS[kind]]
        f *= b["hp"] * b[s] / (a["hp"] * a[s]) if side == "takes" else a[s] / b[s]; z = int(5 * round(20 * (f - 1)))
        if z: out[k] = max(-65, min(90, z))
    return out
KEYS = {"takes phys": "bp", "takes spec": "bs", "does phys": "op", "does spec": "os"}
