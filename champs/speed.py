"""Who moves first: what we believe about the Speed of an opposing Pokemon, corrected by the turn orders the match shows.

Prior: usage of each (nature, Speed points) x chance of a Choice Scarf. Every turn in which both sides attack with the same priority says
"faster" or "slower" than a number we know (our own Speed), and Bayes' rule re-weighs the options. EPS leaves room for what we cannot see
(Quick Claw, a wrong ability...), so one odd turn never rules anything out completely.
"""
from functools import lru_cache
from math import exp, floor
from .dex import NATURES, SPECIES, tid
from .effects import _copy, holding
from .engine import Mon, speed, staged_speed
from .sets import stats, item_odds, _coherence
EPS, RARE = .01, .03          # EPS chosen on 1200 replays (.005 to .08 tried)
GENERIC = ("Jolly:0/32/0/0/0/32", "Adamant:0/32/0/0/0/32", "Adamant:32/32/0/0/0/0", "Brave:32/32/0/0/0/0")      # RARE is shared by these: sets the usage stats do not list

def spe_stat(base, spread):
    nat, p = spread.split(":"); up, dn = NATURES[nat]; return (base + int(p.split("/")[-1]) + 20) * (110 if up == "spe" else 90 if dn == "spe" else 100) // 100

@lru_cache(maxsize=None)
def variant(m, spread, item):
    x = holding(m, item)
    if spread == m.spread: return x
    n = Mon(m.name, x.item, m.ability, m.moves, spread, m.usage); n.sp = m.sp; return n

@lru_cache(maxsize=None)
def options(m, known=False):
    """((Mon, prior probability), ...), one per Speed it can have. m: the set we assume; known: its item is a fact"""
    scarf = tid(m.item or "") == "choicescarf"; odds = item_odds(m.name); ps = 0. if m.mega else float(scarf) if known else min(.95, odds.get("Choice Scarf", 0.))
    other = m.item if not scarf else next((i for i in odds if tid(i) != "choicescarf" and i != "Nothing"), "")
    sp = stats()["pokemon"].get(m.name, {}).get("spreads", {}); tot = sum(sp.values()); L = [(s, (1 - RARE) * p / tot) for s, p in sp.items()] if tot else [(m.spread, 1 - RARE)]
    L += [(s, RARE / len(GENERIC)) for s in GENERIC]; G = {}
    for s, p in L:
        for item, q in (("Choice Scarf", ps), (other, 1 - ps)):
            slow = item == "Choice Scarf" and int(s.split("/")[-1]) < 10
            if q <= 0: continue
            w = p * q * (.05 if slow else 1); k = (spe_stat(m.sp["bs"]["spe"], s), item == "Choice Scarf"); g = G.setdefault(k, [0., -1., None]); g[0] += w
            fit = 9. if s == m.spread and item == m.item else w * exp(_coherence(m.sp, item, s, m.moves))      # the set we already assume stands for its own Speed
            if fit > g[1]: g[1:] = fit, (s, item)
    t = sum(g[0] for g in G.values()); return tuple((variant(m, *g[2]), g[0] / t) for g in G.values())

def modifier(m, weather, boosts, status, tail=False):
    """what multiplies its Speed now, without the Choice Scarf"""
    x = holding(m, ""); return staged_speed(x, weather, boosts, status) * (2 if tail else 1) / x.stats["spe"]

def evidence(form_mon, weather, boosts, status, tail, ours, first, item=None):
    """one observed order. ours: our effective Speed; first: they moved first (already turned around under Trick Room); item: what it held, if known"""
    return (form_mon.sp["bs"]["spe"], modifier(form_mon, weather, boosts, status, tail), ours, bool(first), None if item is None else tid(item) == "choicescarf")

def likelihood(x, ev):
    base, mod, ours, first, scarf = ev; v = spe_stat(base, x.spread); has = tid(x.item or "") == "choicescarf" if scarf is None else scarf
    v = (floor(1.5 * v) if has else v) * mod; return .5 if v == ours else 1 - EPS if (v > ours) == first else EPS

def posterior(m, evs=(), known=False):
    """[(Mon, probability)], most likely first"""
    P = [(x, p) for x, p in options(m, known)]
    for e in evs: P = [(x, p * likelihood(x, e)) for x, p in P]
    t = sum(p for _, p in P); return sorted(((x, p / t) for x, p in P), key=lambda q: -q[1])

def first_chance(P, mod, ours, trick=False):
    """P(we move before it), same priority"""
    v = sum(p * (.5 if speed_of(x) * mod == ours else speed_of(x) * mod < ours) for x, p in P); return 1 - v if trick else v

def speed_of(x): s = x.stats["spe"]; return floor(1.5 * s) if tid(x.item or "") == "choicescarf" else s

def groups(P, mod, marks, most=3, least=.07):
    """Speeds that are faster and slower than the same ones of ours play out the same: [(probability, Mon)], at most `most`"""
    G = {}
    for x, p in P:
        g = G.setdefault(tuple((speed_of(x) * mod > k) - (speed_of(x) * mod < k) for k in marks), [0., 0., None]); g[0] += p
        if p > g[1]: g[1:] = p, x
    L = sorted(G.values(), key=lambda g: -g[0])[:most]; L = [g for g in L if g[0] >= least] or L[:1]; t = sum(g[0] for g in L); return [(g[0] / t, g[2]) for g in L]
