"""Live match: pick, decide every turn, learn at the end.

The session is a list of typed lines (data/live.json). State is always rebuilt from it, so `undo` and resuming are safe.
"""
import json, time
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
import numpy as np
from .dex import DATA, ITEMS, MOVES, SPECIES, NATURES, tid, species, effectiveness
from .engine import react, Mon, WEATHER, damage, duel, instant, move_table, field_weather, speed, staged_speed, priority, move_type, UNRELIABLE, CHARGE_UP, LASTING, BREAKS, SCREEN, fight, heals
from .sets import stats, item_odds
from .team_builder import Meta, load_team, _stat_name
from .updater import importance
from . import battle_model as B, bulk as K, effects as X, memory as R, speed as V

SELF = ("self", "allySide", "allyTeam", "adjacentAllyOrSelf")
NO_INTIM = ("Clear Body", "White Smoke", "Hyper Cutter", "Inner Focus", "Oblivious", "Own Tempo", "Scrappy", "Mirror Armor", "Full Metal Body")
FIRST_TURN = {"fakeout", "firstimpression"}
key = lambda b: tuple(sorted((k, v) for k, v in b.items() if v))
STALL = {"toxic", "toxicspikes", "leechseed", "substitute", "protect", "rest", "recover", "roost", "softboiled", "slackoff", "wish", "synthesis", "moonlight", "strengthsap", "banefulbunker"}
STATUS_NAME = {"brn": "burned", "par": "paralysed", "psn": "poisoned", "tox": "badly poisoned", "slp": "put to sleep", "frz": "frozen", "ywn": "drowsy (Yawn)"}
rnd = lambda h: 0. if h <= 0 else 1. if h >= .99 else max(.05, round(h * 20) / 20)

def plain(name):
    sp = species(name); return sp["from"] if sp["mega"] else sp["name"]

def foe_form(name, mega):
    """opponent's plain name -> the form we should assume"""
    if mega is False: return name
    try: return _stat_name(name)
    except SystemExit: return name

def foe_mon(form, revealed=(), item=None, ability=None):
    """item: what it really holds, when the match has shown it ('' = nothing left); ability: the same"""
    p, _ = B.profile(form); bel = B.slot_belief(form, revealed)
    return X.able(X.holding(_foe(p, tuple(sorted(bel, key=lambda m: -bel[m])[:4])), item), ability)
@lru_cache(maxsize=4096)
def unevolved(m):
    """what it is until it Mega Evolves"""
    if not m.mega: return m
    b = species(m.sp["from"]); return Mon(b["name"], m.item, b["abilities"][0], m.moves, m.spread)
def runs(m): return unevolved(m).ability in X.EXIT                      # Emergency Exit, as long as it has not Mega Evolved
_F = {}
def _foe(p, mv):
    k = (p.name, mv)
    if k not in _F: _F[k] = Mon(p.name, p.item, p.ability, mv, p.spread)
    return _F[k]

# ---------------------------------------------------------------- decision
import os
W = dict(race=.237, switch=.205, ko=.763, hp=.371, best=.487, worst=.45, fail=.164, item=.05, deep=1., wide=4, near=.8, ahead=.14, plan=.73, loop=.105, waste=.13, dull=.05, sets=1., lead=.325, kinds=3, rolls=1)      # chosen on simulated battles, confirmed on others
W.update(json.loads(os.environ.get("CHAMPS_NEW_W") or os.environ.get("CHAMPS_W", "{}")))

@lru_cache(maxsize=None)
def outlook(*a):
    """the 1v1 as we value it: both only attacking, or each side also healing and raising its stats when that pays (W["plan"] mixes the two)"""
    p = W["plan"]; return fight(*a) if p >= 1 else duel(*a) if p <= 0 else (1 - p) * duel(*a) + p * fight(*a)

def screens(S, side): return {k: n for k, n in S["scr_" + side].items() if n > 0}

def assumed(S, n):
    """the set the typed damage was compared with"""
    F = S["foe"].get(n); return foe_mon(foe_form(n, F["mega"] if F else None), (), S["it_foe"].get(n), S["ab_foe"].get(n))

def lasting(S, side, n=None, m=None):
    """what stays when a Pokemon leaves: screens on that side and, for theirs, what its damage has taught us. n: their Pokemon, m: the set we use for it"""
    e = S["hit"].get(n) if side == "foe" and W["sets"] else None; k = sum(h <= 0 for h in S["me"].values()) if side == "me" else 3 - S["foe_left"] if any(o in ("Basculegion", "Basculegion-F", "Houndstone", "Kingambit") for o in S["foe"]) else 0
    return {**screens(S, side), **({"fallen": k} if k else {}), **(K.adjust(assumed(S, n), m or assumed(S, n), e, S["it_foe"].get(n) is not None) if e else {})}

def futile(S, side, m, x, h, st, other):
    """a status move that changes nothing now. side: who uses it; x, h: the user and its HP; st: status of the one in front (Mon `other`)"""
    k = tid(m["name"]); there = "foe" if side == "me" else "me"; b = S["b_" + side]
    if m["cat"] != "Status": return False
    if m["heal"]: return h >= .995
    if m["boosts"] and m["target"] in SELF: return all(b.get(s, 0) >= 6 for s, v in m["boosts"].items() if v > 0) and any(v > 0 for v in m["boosts"].values())
    if k in X.STATUS_MOVE: return bool(st) or X.immune(X.STATUS_MOVE[k], other, m, S["wx"], x)
    if k in SCREEN: return all(S["scr_" + side].get(s, 0) > 0 for s in SCREEN[k]) or k == "auroraveil" and S["wx"] != "Snow"
    return k == "stealthrock" and S["rocks_" + there] or k == "spikes" and S["spikes_" + there] >= 3 or k == "toxicspikes" and S["tspikes_" + there] >= 2

def learned(S, n, m):
    """the set we assume for their Pokemon n, moved to the Speed its turn orders point to"""
    e = S["spd"].get(n); return V.posterior(m, tuple(e), S["it_foe"].get(n) is not None or n in S["nochoice"])[0][0] if e else m

def tempo(S):
    """who moves first against the Pokemon in front of us: (posterior over its sets, what multiplies its Speed now, our Speed now)"""
    n, F = S["foe_active"], S["foe"][S["foe_active"]]; m = foe_mon(foe_form(n, F["mega"]), tuple(sorted(F["rev"])), S["it_foe"].get(n), S["ab_foe"].get(n)); a = S["active"]
    P = V.posterior(m, tuple(S["spd"].get(n, ())), S["it_foe"].get(n) is not None or n in S["nochoice"])
    return P, V.modifier(m, S["wx"], S["b_foe"], S["st_foe"].get(n, ""), S["tw_foe"] > 0), staged_speed(S["sets"][a], S["wx"], S["b_me"], S["st_me"].get(a, "")) * (2 if S["tw_me"] else 1)

def recall(S, md, form, me, bench, hps=None):
    """what the opponent model needs to know about this match: arguments for `predict`"""
    a = S["active"]; hps = {foe_form(n, f["mega"]): 100 * f["hp"] for n, f in S["foe"].items() if f["hp"] > 0 and n != S["foe_active"]} if hps is None else hps
    return dict(hist=S["hist"].get(S["foe_active"]), seen=S["log"].see("foe", "me", form, me) if S["log"] else None, foe_last=S["my_last"], hps=hps, dead=(3 - S["foe_left"], sum(h <= 0 for h in S["me"].values())))

PLAIN = ("focussash", "lifeorb", "choiceband", "choicespecs", "assaultvest", "leftovers", "sitrusberry", "rockyhelmet")
@lru_cache(maxsize=None)
def kinds(name, shown=()):
    """((item, probability), ...): the few items that change most what it does, without the Choice Scarf (speed.py). shown: moves it used"""
    od = {i: p for i, p in item_odds(name).items() if i != "Nothing" and tid(i) != "choicescarf" and not ITEMS.get(tid(i), {}).get("mega")}; status = any(MOVES[m]["cat"] == "Status" for m in shown if m in MOVES); L = defaultdict(lambda: ["", 0., 0.])
    for i, p in od.items():
        k = tid(i)
        if status and k in ("choiceband", "choicespecs", "assaultvest"): continue
        g = L[k if k in PLAIN else ITEMS.get(k, {}).get("boost") or "other"]; g[2] += p
        if p > g[1]: g[0], g[1] = i, p
    q = sorted(L.values(), key=lambda g: -g[2])[:int(W["kinds"])]; q = [g for g in q if g[2] >= .12] or q[:1]; t = sum(g[2] for g in q); return tuple((g[0], g[2] / t) for g in q)

def decide(S, md, bring=None):
    """`_decide` averaged over the Speeds the opponent may have: only groups that change who moves first are kept apart"""
    S = {**extras(), **S}; P, mod, ours = tempo(S); tail = 2 if S["tw_me"] else 1
    G = V.groups(P, mod, [ours] + [speed(S["sets"][n], S["wx"]) * tail for n, h in S["me"].items() if h > 0 and n != S["active"]]); tot = {}; how = {}
    n = S["foe_active"]; S["mixed"] = False
    if W["kinds"] > 1 and S["it_foe"].get(n) is None and not S["hit"].get(n) and not G[0][1].mega:
        R_ = kinds(G[0][1].name, tuple(sorted(tid(i) for i in (S["foe"][n]["rev"])))); S["mixed"] = bool(R_)
        G = [(p * q, X.holding(foe, i)) for p, foe in G for i, q in (R_ if R_ and tid(foe.item or "") != "choicescarf" else ((foe.item, 1.),))]; G = sorted(G, key=lambda g: -g[0])[:4]; t = sum(p for p, _ in G); G = [(p / t, foe) for p, foe in G]
    for p, foe in G:
        b = {}; res, probs, cats = _decide(S, md, b, foe, W["deep"] > 0)
        for v, k, w in res: tot[k, w] = tot.get((k, w), 0) + p * v
        for w, n in b.items(): how.setdefault(w, {}); how[w][n] = how[w].get(n, 0) + p
    if bring is not None: bring.update({w: max(q, key=q.get) for w, q in how.items()})
    return sorted(((v, k, w) for (k, w), v in tot.items()), key=lambda q: -q[0]), probs, cats

def _decide(S, md, bring=None, foe=None, deep=False, few=None):
    """S: dict(me={name:hp}, sets={name:Mon}, active, foe={plain:dict(hp,rev,mega)}, foe_active, unseen=[plain], foe_left=int,
    b_me, b_foe (stages), st_me={name:status}, st_foe={plain:status}, prev, last, my_last, my_entry, foe_entry, rocks_me, rocks_foe)
    Optional, see `extras`: weather, hazard layers, Substitute, Protect, Libero type, turns badly poisoned, what they did so far,
    items the match has shown (it_foe). bring: a dict that receives who should come in after each of our pivot moves.
    -> (ranked [(value, kind, name)], predicted action probabilities, class probabilities)"""
    act, fa = S["active"], S["foe_active"]; F = S["foe"][fa]; form = foe_form(fa, F["mega"]); me = X.retyped(S["sets"][act], S["ty_me"]); foe = X.retyped(foe, S["ty_foe"])
    bench = {}; upx, upy = tid(S["up_me"] or ""), tid(S["up_foe"] or ""); back_order = 1 if S["tr"] else -1; twx, twy = (2 if S["tw_me"] else 1), (2 if S["tw_foe"] else 1); trn = max(0, S["tr"] - 1)
    for n, f in S["foe"].items():
        if n != fa and f["hp"] > 0: bench[foe_form(n, f["mega"])] = 1.
    slots = S["foe_left"] - 1 - len(bench)
    if slots > 0 and S["unseen"]:
        for n in S["unseen"]: bench[foe_form(n, False if S.get("foe_mega_used") else None)] = min(1, slots / len(S["unseen"]))
    probs, cats, _ = md.predict(form, me.name, 100 * F["hp"], 100 * S["me"][act], S["prev"], F["rev"], tuple(sorted(S["my_rev"].get(act, ()))), bench if S["foe_left"] > 1 else {}, S["last"] if tid(S["it_foe"].get(fa) or "").startswith("choice") else None, S["last"], **recall(S, md, form, me.name, bench))
    if S["enc_foe"] and not upy:                                        # Encore: that move again, or a switch
        t = sum(p for (k, _), p in probs.items() if k == "switch"); m = S["enc_foe"][0]; probs = {**{q: p for q, p in probs.items() if q[0] == "switch"}, ("status" if MOVES[tid(m)]["cat"] == "Status" else "attack", m): max(1 - t, 1e-9)}
    else:                                                               # what would change nothing now is hardly ever used, and a move without uses left never
        gone_ = S["used_foe"].get(fa, {}); q = {k: p * (0 if gone_.get(k[1], 0) >= MOVES[tid(k[1])]["pp"] else W["dull"] if k[0] == "status" and not MOVES[tid(k[1])]["heal"] and futile(S, "foe", MOVES[tid(k[1])], foe, F["hp"], S["st_me"].get(act, ""), me) else 1) if k[0] != "switch" else p for k, p in probs.items()}
        if sum(q.values()) > 1e-6: t = sum(q.values()); probs = {k: p / t for k, p in q.items()}
    if upy: probs = {("attack", S["up_foe"]): 1.}                       # in the middle of a two-turn move: it can neither choose nor switch
    keep = {}                                                           # drop what is very unlikely, but never the weight of a whole class: switches used to vanish while their bench was unknown
    for c in B.CATS:
        q = sorted(((k, p) for k, p in probs.items() if k[0] == c), key=lambda z: -z[1]); t = sum(p for _, p in q); q = q[:few or 6]
        if t > .004: z = sum(p for _, p in q); keep.update({k: p * t / z for k, p in q})
    if few: keep = dict(sorted(keep.items(), key=lambda z: -z[1])[:few])
    tot = sum(keep.values()); probs = {k: p / tot for k, p in sorted(keep.items(), key=lambda z: -z[1])}
    seen = lambda n: next((m for m in S["foe"] if species(m)["base"] == species(n)["base"]), None)
    foe_bench = [(learned(S, seen(n), foe_mon(n, S["foe"][seen(n)]["rev"] and tuple(sorted(S["foe"][seen(n)]["rev"])) or () if seen(n) else (), S["it_foe"].get(seen(n)), S["ab_foe"].get(seen(n)))), S["foe"][seen(n)]["hp"] if seen(n) else 1., w, S["st_foe"].get(seen(n), "") if seen(n) else "") for n, w in bench.items()]
    mine = [n for n, h in S["me"].items() if h > 0 and n != act]
    LM = lasting(S, "me"); KM = key(LM)                                 # our screens stay when we switch; so do theirs, with what we learned about each of them
    LF = lambda m: lasting(S, "foe", seen(m.name) or m.name, m)
    mat = lambda h: 0. if h <= 0 else W["ko"] + W["hp"] * h
    ok_st = lambda s: s if s in ("brn", "par", "psn", "tox") else ""
    def race(x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, lock=None, rest=()):
        r = outlook(x, y, rnd(hx), rnd(hy), key(bx), key(by), ok_st(sx), ok_st(sy), False, w, wt if w else 99, min(nx, 6), min(ny, 6), lock, trn)
        for m, h, st in rest if lock else ():                           # locked by a Choice item: the way out is a switch, and they get a free hit on whoever comes in
            h -= max((d for _, d, _ in _table(y, m, w, rnd(hy), rnd(h), key(by))), default=0) if h > 0 else 0
            if h > 0: r = max(r, outlook(m, y, rnd(h), rnd(hy), KM, key(by), ok_st(st), ok_st(sy), False, w, wt if w else 99, 0, min(ny, 6), None, trn) - W["switch"] / W["race"])      # the same price as switching now
        return r
    def arrive(m, h, st, side, ts):                                     # entry hazards on one side; ts: toxic spikes there now
        return X.enter_hazards(m, h, st, S["rocks_" + side], S["spikes_" + side], ts, effectiveness)
    def leaf(x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, ts_me, ts_foe, lock, out_me, out_foe, upx, upy):
        hp_me = {**S["me"], **({act: out_me} if out_me is not None else {})}; rest = [(S["sets"][n], *arrive(S["sets"][n], hp_me[n], S["st_me"].get(n, ""), "me", ts_me)[:2]) for n in S["me"] if n != x.name and hp_me[n] > 0]; v = mat(hx) - mat(hy)
        if hx <= 0 and not rest: return -3.
        if hy <= 0 and S["foe_left"] <= 1: return 3.
        if W["best"] or W["worst"]: v += team(x, hx, bx, sx, y, hy, by, sy, w, wt, rest, out_foe)
        # a Mega that has not evolved yet brings its weather with its first move
        if hy > 0 and y.mega and not y_evolved(y) and y.ability in WEATHER: w, wt = WEATHER[y.ability], 5
        if hx > 0 and hy > 0:
            ko = lambda h: mat(hy) + answer(x, h, bx, sx, nx, y, w, wt, ts_foe, lock, rest, out_foe) if S["foe_left"] > 1 else 3.      # what it is worth to finish it with h HP left
            if upy: v += landing(x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, lock, rest, upy, ko)
            elif upx:                                                   # our own two-turn move lands next turn
                h2 = hy - min(1, damage(x, y, MOVES[upx]["name"], w, hx, hy, sx == "brn", boosts={**bx, **{"d_" + k: q for k, q in by.items()}}) / y.stats["hp"]) * MOVES[upx]["acc"] / 100
                v += mat(hy) - mat(h2) + W["race"] * race(x, hx, bx, sx, nx, y, h2, by, sy, ny, w, wt, lock, rest) if h2 > 0 else ko(hx)
            else: v += W["race"] * race(x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, lock, rest)
            v += nod("foe", y, sy) - nod("me", x, sx)
            v += poison_cost(x, sx) * -1 + poison_cost(y, sy)
        elif hy > 0: v += W["race"] * max(race(m, h, LM, st, 0, y, hy, by, sy, ny, w, wt) if h > 0 else -1. for m, h, st in rest)
        elif hx > 0: v += answer(x, hx, bx, sx, nx, y, w, wt, ts_foe, lock, rest, out_foe)
        return v
    def lost(side, m):
        """turns it has already lost to its sleep, counting this one"""
        n = m.name if side == "me" else seen(m.name) or m.name; here = n == (act if side == "me" else fa); return S["nap"].get((side, n), 0) + (here and S["st_" + side].get(n) in X.ASLEEP)
    def nod(side, m, st): return (.35, .2, 0.)[min(2, lost(side, m))] if st in X.ASLEEP else .2 if st == "ywn" else 0.
    def team(x, hx, bx, sx, y, hy, by, sy, w, wt, rest, out_foe):
        """who is left on both sides: does each of theirs have an answer among ours, and how bad is the worst one of theirs for each of ours"""
        A = [(x, hx, key(bx), sx)] * (hx > 0) + [(m, h, KM, st) for m, h, st in rest if h > 0]
        O = [(y, hy, key(by), sy, 1.)] * (hy > 0) + [(m, h, key(LF(m)), st, p) for m, h, p, st in foe_bench if m.name != y.name and h > 0]
        if y.name != foe.name and (F["hp"] if out_foe is None else out_foe) > 0: O.append((X.retyped(foe, None), F["hp"] if out_foe is None else out_foe, key(LF(foe)), S["st_foe"].get(fa, ""), 1.))
        if not A or not O: return 0.
        wt = wt if w else 99; R_ = [[outlook(a, b, rnd(h), rnd(g), i, j, ok_st(s), ok_st(t), False, w, wt) for b, g, j, t, _ in O] for a, h, i, s in A]
        return W["best"] * sum(q[4] * max(r[k] for r in R_) for k, q in enumerate(O)) / sum(q[4] for q in O) + W["worst"] * sum(map(min, R_)) / len(A)
    def answer(x, hx, bx, sx, nx, y, w, wt, ts_foe, lock, rest, out_foe):
        """y has fainted: they choose the best answer"""
        r = []; v = 0.; left = 1.
        back = [(X.retyped(foe, None), F["hp"] if out_foe is None else out_foe, 1., S["st_foe"].get(fa, ""))] if y.name != foe.name else []      # the one that left can return
        for m, h, p, st in [q for q in foe_bench if q[0].name != y.name] + back:
            if h <= 0: continue
            h, st, _ = arrive(m, h, st, "foe", ts_foe); r.append((race(x, hx, bx, sx, nx, m, h, LF(m), st, 0, w, wt, lock, rest) if h > 0 else 1., p))
        for q, p in sorted(r): v += W["race"] * q * left * p; left *= 1 - p
        return v
    def landing(x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, lock, rest, up, ko):
        """they are in the middle of a two-turn move: next turn it lands on whoever we leave in front of it"""
        m = MOVES[up]; hurt = lambda z, h, st, b: min(h, damage(y, z, m["name"], w, hy, max(h, .01), sy == "brn", boosts={**by, **{"d_" + k: q for k, q in b.items()}}) / z.stats["hp"] * m["acc"] / 100); r = []
        first = (staged_speed(x, w, bx, sx) * twx > staged_speed(y, w, by, sy) * twy) != (trn > 0); hit = max((d for n, d, _ in _table(x, y, w, rnd(hx), rnd(hy), key({**bx, **{"d_" + k: q for k, q in by.items()}})) if not lock or n == lock), default=0)
        if hy >= .99 or y.ability == "Disguise": hit = min(hit, .125) if y.ability == "Disguise" else min(hit, hy - .01) if tid(y.item or "") == "focussash" or y.ability == "Sturdy" else hit
        if first and up not in X.AWAY and hit >= hy: return ko(hx)
        h = hx - hurt(x, hx, sx, bx); y2 = hy - (hit if (h > 0 and not first) or (first and up not in X.AWAY) else 0)      # moving first against somebody out of reach is a wasted move
        if h > 0: r.append(mat(h) - mat(hx) + (mat(hy) - mat(y2) + W["race"] * race(x, h, bx, sx, nx, y, y2, by, sy, ny, w, wt, lock, rest) if y2 > 0 else ko(h)))
        else: r.append(-mat(hx) + (W["race"] * max(race(q, k, LM, st, 0, y, hy, by, sy, ny, w, wt) if k > 0 else -1. for q, k, st in rest) if rest else -3.))
        for q, k, st in rest:
            if k <= 0: continue
            k2 = k - hurt(q, k, st, LM); r.append(mat(k2) - mat(k) - W["switch"] + W["race"] * (race(q, k2, LM, st, 0, y, hy, by, sy, ny, w, wt) if k2 > 0 else -1.))
        return max(r)
    def cling(d, ours):
        """chance that a Pokemon with all its HP survives any single hit"""
        a, s = tid(d.item or "") == "focussash", d.ability == "Sturdy"
        if ours or d.mega: return float(a or s)
        n = seen(d.name)
        if d.item and S["it_foe"].get(n) is None and not (S.get("mixed") and d.name == foe.name): a = item_odds(d.name).get("Focus Sash", 0.)
        if d.ability in ("Stamina", "Sturdy", "Rock Head") and S["ab_foe"].get(n) is None: s = stats()["pokemon"].get(d.name, {}).get("abilities", {}).get("Sturdy", float(s))
        return 1 - (1 - a) * (1 - s)
    def y_evolved(y): return y.base == species(fa)["base"] and F["mega"] is True
    leavers = None
    def pivot_in(n_max=3):
        """who they bring in after U-turn and the like: [(foe_bench entry, probability)]"""
        nonlocal leavers
        if leavers is None:
            q = md.switches(bench, me.name) if S["foe_left"] > 1 else {}; top = sorted(q.items(), key=lambda z: -z[1])[:n_max]; t = sum(p for _, p in top)
            leavers = [(next(e for e in foe_bench if e[0].name == species(n)["name"]), p / t) for n, p in top]
        return leavers
    def others_in(y, n_max=3):
        """the same for one that came in this turn and has to leave again: the one it replaced can return"""
        if y.name not in back_in:
            E = [e for e in foe_bench if e[0].name != y.name] + [(X.retyped(foe, None), F["hp"], 1., S["st_foe"].get(fa, ""))]; q = md.switches({**{n: p for n, p in bench.items() if species(n)["name"] != y.name}, form: 1.}, me.name)
            top = sorted(((e, q.get(e[0].name, next((p for n, p in q.items() if species(n)["name"] == e[0].name), 0.))) for e in E), key=lambda z: -z[1])[:n_max]; t = sum(p for _, p in top) or 1.
            back_in[y.name] = [(e, p / t) for e, p in top if p > 0]
        return back_in[y.name]
    back_in = {}
    def follow(kind, what, ok, ow, x, hx, bx, sx, nx, y, hy, by, sy, ny, w, wt, tsm, tsf, lock, ox, oy, ax, ay, ux, uy, order):
        """both are still standing: value of playing the next turn too, with what they would probably do then"""
        T = dict(S); yn = seen(y.name) or next((o for o in S["unseen"] if species(o)["base"] == y.base), fa); stay, held = x.name == act, y.name == foe.name
        T["me"] = {**S["me"], **({act: ox} if ox is not None else {}), x.name: hx}; T["mixed"] = S.get("mixed", False); T["sets"] = {**S["sets"], x.name: x}; T["active"] = x.name; T["ty_me"] = T["ty_foe"] = None
        moved = kind == "move" and x.mega and stay and S["me_mega"] is None; T["me_mega"] = act if kind == "move" and me.mega and S["me_mega"] is None else S["me_mega"]
        G = {n: dict(f) for n, f in S["foe"].items()}
        if oy is not None: G[fa]["hp"] = oy
        g = G.setdefault(yn, dict(hp=hy, rev=set(), mega=False if S.get("foe_mega_used") else None)); g["hp"] = hy
        if ok != "switch":
            G[fa]["rev"] = set(G[fa]["rev"]) | {ow}
            if G[fa]["mega"] is None: G[fa]["mega"] = foe.mega
        T["foe"], T["foe_active"] = G, yn; T["unseen"] = [o for o in S["unseen"] if o not in G] if len(G) < 3 else []; T["foe_mega_used"] = any(f["mega"] for f in G.values())
        T["scr_me"], T["scr_foe"] = ({k: b[k] - 1 for k in ("rf", "ls") if b.get(k, 0) > 1} for b in (bx, by)); bx, by = ({k: v for k, v in b.items() if k not in LASTING} for b in (bx, by))
        if kind == "move" and stay: T["used_me"] = {**S["used_me"], act: {**S["used_me"].get(act, {}), what: S["used_me"].get(act, {}).get(what, 0) + 1}}
        T["stuck"] = S["stuck"] if stay and held else 0; T["loop"] = S["loop"] + 1 if kind == "move" and MOVES[tid(what)]["cat"] == "Status" and MOVES[tid(what)]["heal"] and stay and held and hx - hy <= S["me"][act] - F["hp"] + .05 and hy > F["hp"] - .03 else 0
        T["nap"] = {**S["nap"], **({("me", x.name): lost("me", x)} if sx in X.ASLEEP else {}), **({("foe", yn): lost("foe", y)} if sy in X.ASLEEP else {})}; up = lambda s: "" if s == "ywn" else s      # leaving ends the drowsiness
        T["ab_foe"] = {**S["ab_foe"], **({yn: X.BUSTED} if y.ability == X.BUSTED else {})}
        T.update(b_me=bx, b_foe=by, st_me={**{n: up(s) for n, s in S["st_me"].items()}, x.name: sx}, st_foe={**{n: up(s) for n, s in S["st_foe"].items()}, yn: sy}, tox_me=nx, tox_foe=ny, wx=w, wxt=wt, tspikes_me=tsm, tspikes_foe=tsf, my_entry=not stay, foe_entry=not held, sub_me=ux, sub_foe=uy, tr=trn, tw_me=max(0, S["tw_me"] - 1), tw_foe=max(0, S["tw_foe"] - 1),
                 up_me=MOVES[ax]["name"] if ax else None, up_foe=MOVES[ay]["name"] if ay else None, prot_me=kind == "move" and tid(what) in X.PROTECT, prot_foe=ok == "status" and tid(ow) in X.PROTECT,
                 my_last=lock if lock else what if kind == "move" and stay else None, last=ow if ok != "switch" and held else None, prev=ok, disabled=S.get("disabled", ()) if stay else ())
        for n_, side in ((tid(what) if kind == "move" else "", "foe"), (tid(ow) if ok == "status" else "", "me")):
            if n_ == "stealthrock": T["rocks_" + side] = True
            elif n_ == "spikes": T["spikes_" + side] = min(3, S["spikes_" + side] + 1)
        t = S["enc_foe"]; T["enc_foe"] = (t[0], t[1] - 1) if t and t[1] > 1 and held else None
        if kind == "move" and tid(what) == "encore" and held and not ay and not S["enc_foe"]:      # on a target that is already locked it fails
            z = ow if ok != "switch" and order != "me" else S["last"]
            if z and tid(z) not in ("encore", "struggle"): T["enc_foe"] = (z, 2 if order == "me" else 3)      # three of its moves, counting the one of this turn if it was still to come
        h = list(S["hist"].get(fa, (0, 0, 0, 0))); B.remember(h, ok); T["hist"] = {**S["hist"], fa: h}
        if S["log"]:
            q = S["log"].copy(); q.turn += 1; q.add("foe", form, act, R.kind(ok, ow)); q.add("me", act, form, 3 if kind == "switch" else R.kind("status" if MOVES[tid(what)]["cat"] == "Status" else "attack", what)); T["log"] = q
        if kind == "move": T["my_rev"] = {**S["my_rev"], act: set(S["my_rev"].get(act, ())) | {what}}
        return _decide(T, md, None, y, False, 5)[0][0][0]
    def one(kind, what, ok, ow, into=None, deep=False):
        xn, hx, bx, sx, nx = act, S["me"][act], {**S["b_me"], **LM}, S["st_me"].get(act, ""), S["tox_me"]; y, hy, by, sy, ny = foe, F["hp"], {**S["b_foe"], **LF(foe)}, S["st_foe"].get(fa, ""), S["tox_foe"]; x_in = y_in = False
        w, wt = S["wx"], S["wxt"]; tsm, tsf = S["tspikes_me"], S["tspikes_foe"]; ux, uy = S["sub_me"], S["sub_foe"]
        if ok == "switch":
            y, hy, _, sy = next(q for q in foe_bench if q[0].name == species(ow)["name"]); by, ny, uy, y_in = LF(y), 0, False, True; hy, sy, tsf = arrive(y, hy, sy, "foe", tsf)
        x = me
        if kind == "switch":
            xn = what; x = S["sets"][xn]; hx, bx, sx, nx, ux, x_in = S["me"][xn], dict(LM), S["st_me"].get(xn, ""), 0, False, True; hx, sx, tsm = arrive(x, hx, sx, "me", tsm)
        if x_in and X.entry_ability(x, S["me_mega"] == xn) == "Intimidate" and y.ability not in NO_INTIM: by["atk"] = by.get("atk", 0) - 1
        if y_in and X.entry_ability(y, y_evolved(y)) == "Intimidate" and x.ability not in NO_INTIM: bx["atk"] = bx.get("atk", 0) - 1
        for m, came in sorted(((x, x_in), (y, y_in)), key=lambda q: -q[0].stats["spe"]):      # weather: arrivals, then Mega Evolutions; the slower one stays
            z = X.entry_weather(m, m is x and S["me_mega"] == xn or m is y and y_evolved(y)) if came else None
            if z: w, wt = z, 5
        for m, evolves in sorted(((x, kind == "move" and x.mega and S["me_mega"] is None), (y, ok != "switch" and y.mega and F["mega"] is None)), key=lambda q: -q[0].stats["spe"]):
            if evolves and m.ability in WEATHER: w, wt = WEATHER[m.ability], 5
        wake = (X.awake(sy, S["nap"].get(("foe", fa), 0)), X.awake(sx, S["nap"].get(("me", act), 0))); born = (sy, sx); acts = []
        if kind == "move" and wake[1] > 0: m = MOVES[tid(what)]; acts.append((priority(x, m, hx), staged_speed(x, w, bx, sx) * twx, 1, m))
        if ok != "switch" and wake[0] > 0: m = MOVES[tid(ow)]; acts.append((priority(y, m, hy), staged_speed(y, w, by, sy) * twy, 0, m))
        acts.sort(key=lambda q: (-q[0], back_order * q[1], q[2]))
        # one side: (HP, stages, status, Mon, behind a Substitute, protecting move of this turn, HP of the one that pivoted out, two-turn move it is in the middle of)
        states = [(1., (hx, tuple(bx.items()), sx, x, ux, "", None, upx if kind == "move" and wake[1] > 0 else ""), (hy, tuple(by.items()), sy, y, uy, "", None, upy if ok != "switch" and wake[0] > 0 else ""), 0., False, w, wt, tsm, tsf)]
        def swap(mine_, X_, Y_, e, bon, w, wt, tsm, tsf):
            """the mover leaves and e = (Mon, HP, status) comes in"""
            (ha, *_), other = (X_, Y_) if mine_ else (Y_, X_); m, h0, st0 = e; h, st, ts = arrive(m, h0, st0, "me" if mine_ else "foe", tsm if mine_ else tsf); evo = S["me_mega"] == m.name if mine_ else False
            if X.entry_ability(m, evo) == "Intimidate" and other[3].ability not in NO_INTIM: b = dict(other[1]); b["atk"] = max(-6, b.get("atk", 0) - 1); other = (other[0], tuple(b.items()), *other[2:])
            z = X.entry_weather(m, evo)
            if z: w, wt = z, 5
            new = (h, key(LM if mine_ else LF(m)), st, m, False, "", ha, ""); bon += (1 if mine_ else -1) * (mat(ha) - mat(h0))      # the bench changed too
            return (new, other, bon, w, wt, ts, tsf) if mine_ else (other, new, bon, w, wt, tsm, ts)
        def exits(z, ours):
            """z leaves if this hit takes it to half HP"""
            if not runs(z): return False
            if ours: return not (S["me_mega"] == z.name or kind == "move" and z.name == act and z.mega and S["me_mega"] is None) and any(h > 0 and n != z.name for n, h in S["me"].items())
            if z.name == foe.name: return not (F["mega"] is True or F["mega"] is None and z.mega and ok != "switch") and S["foe_left"] > 1
            return not (seen(z.name) and S["foe"][seen(z.name)]["mega"] is True) and S["foe_left"] > 1
        def leave(ours, X_, Y_, bon, w, wt, tsm, tsf):
            """Emergency Exit -> [(probability, both sides, value so far, field)]"""
            z = (X_ if ours else Y_)[3]; first_one = z.name == (act if ours else foe.name)
            if ours: new = [((S["sets"][n], h, S["st_me"].get(n, "")), 1.) for n, h in S["me"].items() if h > 0 and n != z.name]
            else: new = [((e[0], e[1], e[3]), c) for e, c in (pivot_in() if first_one else others_in(z))]
            r = []
            for e, c in new:
                a_, b_, *f = swap(ours, X_, Y_, e, bon, w, wt, tsm, tsf)
                if not first_one: a_, b_ = ((*a_[:6], X_[6], a_[7]), b_) if ours else (a_, (*b_[:6], Y_[6], b_[7]))      # the HP kept there is that of the one in front at the start of the turn
                r.append((c, a_, b_, *f))
            if ours and len(r) > 1: r = [max(r, key=lambda q: q[3] + leaf(q[1][3], q[1][0], dict(q[1][1]), q[1][2], 0, q[2][3], q[2][0], dict(q[2][1]), q[2][2], 0, q[4], q[5], q[6], q[7], None, q[1][6], q[2][6], "", ""))]      # we choose the best one
            return r or [(1., X_, Y_, bon, w, wt, tsm, tsf)]
        for pos, (_, _, mine_, m) in enumerate(acts):
            nxt = []; mid = tid(m["name"]); sg = 1 if mine_ else -1; other = S["foe_left"] - 1 if mine_ else len(mine)
            work = [(old, None, None, False) for old in states]
            while work:
                old, R0, C0, up_ = work.pop(); p, X_, Y_, bon, flinch, w, wt, tsm, tsf = old
                if X_[0] <= 0 or Y_[0] <= 0: nxt.append(old); continue
                if flinch and pos == 1: nxt.append((p, (*X_[:7], "") if mine_ else X_, Y_ if mine_ else (*Y_[:7], ""), *old[3:])); continue      # flinching also ends its two-turn move
                (ha, ba, sa, a, ua, ga, ta, up), (hd, bd, sd, d, ud, gd, td, away) = (X_, Y_) if mine_ else (Y_, X_); ba, bd = dict(ba), dict(bd); phys = "contact" in m["flags"]
                if sa and not up_ and (sa in X.ASLEEP or sa == "par"):         # asleep, frozen or paralysed: does it act?
                    c = wake[mine_] if sa == born[mine_] else X.awake(sa, 0)
                    if c < 1: nxt.append((p * (1 - c), *old[1:]))
                    if c > 0: z = (ha, tuple(ba.items()), "" if sa in X.ASLEEP else sa, a, ua, ga, ta, up); work.append(((p * c, *((z, Y_) if mine_ else (X_, z)), *old[3:]), None, None, True))
                    continue
                start = m["charge"] and up != mid and not instant(a, m, w); up = mid if start else ""; a = X.retyped(a, X.type_after(a, m["name"], w)); hit = 1. if mid == "toxic" and "Poison" in a.sp["types"] else m["acc"] / 100
                def out(q, ha=ha, sa=sa, ua=ua, ga=ga, hd=hd, bd_=None, sd=sd, ud=ud, bon=bon, fl=False, w=w, wt=wt, tsm=tsm, tsf=tsf, d_=d, go=False, up=up, away=away, ex=False):
                    if q <= 0: return
                    A, D = (max(0, ha), tuple(ba.items()), sa, a, ua, ga, ta, up), (hd, tuple((bd if bd_ is None else bd_).items()), sd, d_, ud, gd, td, away); P_ = (A, D) if mine_ else (D, A)
                    new = [((S["sets"][into], S["me"][into], S["st_me"].get(into, "")), 1.)] if mine_ and into else [((e[0], e[1], e[3]), c) for e, c in pivot_in() if e[0].name != y.name] if not mine_ else []
                    for c0, X1, Y1, b1, *f1 in leave(not mine_, *P_, bon, w, wt, tsm, tsf) if ex else [(1., *P_, bon, w, wt, tsm, tsf)]:      # Emergency Exit; who leaves before moving does not move
                        if go and ha > 0 and new and (mine_ or y is foe):                               # U-turn, Flip Turn...: the next one is already there for whatever happens later in the turn
                            t = sum(c for _, c in new)
                            for e, c in new: X2, Y2, b2, *f2 = swap(mine_, X1, Y1, e, b1, *f1); nxt.append((p * q * c0 * c / t, X2, Y2, b2, fl or ex, *f2))
                        else: nxt.append((p * q * c0, X1, Y1, b1, fl or ex, *f1))
                go = mid in X.PIVOT; crash = .5 if m["crash"] and a.ability != "Magic Guard" else 0
                if mid in CHARGE_UP and (start or m["charge"] and instant(a, m, w) and (upx if mine_ else upy) != mid): ba["spa"] = min(6, ba.get("spa", 0) + 1)
                if start: out(1.); continue                             # first half: no damage, and out of reach if it is Dig, Fly, Phantom Force...
                far = X.reach(a, d, m, away) if m["cat"] != "Status" or m["target"] in ("normal", "any", "adjacentFoe", "allAdjacentFoes", "allAdjacent", "randomNormal") else 1
                if not far: out(1., ha=ha - crash, bon=bon - (W["switch"] if mine_ and upy else 0)); continue      # it misses; if we knew, the turn is wasted
                if gd and "protect" in m["flags"]:
                    c, z, low = X.SHIELD.get(gd, (0, None, None)) if phys else (0, None, None)
                    if low: ba[low] = max(-6, ba.get(low, 0) - 1)
                    out(1., ha=ha - crash - (c if a.ability != "Magic Guard" else 0), sa=z if z and not sa and not X.immune(z, a) else sa); continue
                if m["cat"] == "Status":
                    own = m["target"] in SELF
                    if mid in X.PROTECT:
                        q = 1 / 3 if S["prot_me" if mine_ else "prot_foe"] else 1.; out(q, ga=mid); out(1 - q); continue
                    if mid == "substitute":
                        if ha > .25 and not ua: out(1., ha=ha - .25, ua=True)
                        else: out(1.)
                        continue
                    if mid in X.WEATHER_MOVE: out(1., w=X.WEATHER_MOVE[mid], wt=5, go=go); continue
                    ha2, sd2, bon2, ts2 = ha, sd, bon, [tsm, tsf]; blocked = ud and not own and "sound" not in m["flags"]
                    if m["heal"] and ha >= .995 or m["boosts"] and own and any(v > 0 for v in m["boosts"].values()) and all(ba.get(k, 0) >= 6 for k, v in m["boosts"].items() if v > 0) or mid in X.STATUS_MOVE and sd \
                            or mid in SCREEN and all(ba.get(k) for k in SCREEN[mid]) or mid == "stealthrock" and S["rocks_" + ("foe" if mine_ else "me")]: bon2 -= sg * W["waste"]      # it changes nothing: a turn given away
                    if m["heal"]:
                        ha2 = min(1, ha + heals(m, w))
                        if mid == "rest" and ha < .995: sa = "slp"
                    if mid in SCREEN and (mid != "auroraveil" or w == "Snow"):
                        for k in SCREEN[mid]: ba[k] = ba.get(k) or (8 if tid(a.item or "") == "lightclay" or not mine_ and S["it_foe"].get(fa) is None else 5)
                    if mid == "haze": ba, bd = ({k: v for k, v in b.items() if k in LASTING} for b in (ba, bd))
                    if mid == "defog": bd = {k: v for k, v in bd.items() if k not in ("rf", "ls")}
                    if m["boosts"]:
                        tgt = ba if own else bd
                        if own or not blocked and d.ability not in ("Magic Bounce", "Good as Gold"):
                            for k, v in m["boosts"].items(): tgt[k] = max(-6, min(6, tgt.get(k, 0) + v))
                    if mid in X.STATUS_MOVE and not sd and not blocked and not X.immune(X.STATUS_MOVE[mid], d, m, w, a): sd2 = "ywn" if mid == "yawn" else X.STATUS_MOVE[mid]
                    there = "foe" if mine_ else "me"
                    if mid == "stealthrock": bon2 += sg * (0 if S["rocks_" + there] else .13 * other)
                    elif mid == "toxicspikes":
                        if ts2[mine_] < 2: ts2[mine_] += 1; bon2 += sg * .07 * other
                    elif mid == "spikes": bon2 += sg * (.07 * other if S["spikes_" + there] < 3 else 0)
                    elif mid == "stickyweb": bon2 += sg * .07 * other
                    elif mid == "encore":
                        z = (ow if pos == 1 and ok != "switch" else S["last"] if d is y and ok != "switch" else None) if mine_ else (what if pos == 1 and kind == "move" else S["my_last"] if kind == "move" else None)
                        if z and tid(z) != "encore" and not (mine_ and S["enc_foe"]):      # they repeat it for three turns, unless they leave: what that is worth, by the 1v1 with only that move
                            f1 = outlook(d, a, rnd(hd), rnd(ha), key(bd), key(ba), ok_st(sd), ok_st(sa), False, w, wt if w else 99, 0, 0, MOVES[tid(z)]["name"], trn); f0 = outlook(d, a, rnd(hd), rnd(ha), key(bd), key(ba), ok_st(sd), ok_st(sa), False, w, wt if w else 99, 0, 0, None, trn)
                            bon2 += sg * W["race"] * .5 * max(0., f0 - f1)
                    elif mid in ("taunt", "leechseed", "trickroom", "tailwind", "reflect", "lightscreen", "auroraveil"): bon2 += sg * .08
                    out(hit, ha=ha2, sd=sd2, bon=bon2, tsm=ts2[0], tsf=ts2[1], go=go and not (gd or not own and d.ability in ("Magic Bounce", "Good as Gold"))); out(1 - hit); continue
                fail = (mid in FIRST_TURN and not (S["my_entry"] if mine_ else S["foe_entry"])) or (mid in UNRELIABLE and mid not in FIRST_TURN) \
                    or (mid in ("suckerpunch", "thunderclap") and (pos == 1 or (mine_ and (ok != "attack")) or (not mine_ and (kind == "switch" or MOVES[tid(what)]["cat"] == "Status"))))
                if fail: out(1., bon=bon - sg * (W["fail"] if ok == "status" or not mine_ and kind == "move" and MOVES[tid(what)]["cat"] == "Status" else 0)); continue      # they got a free turn
                ex = hd > .5 and exits(d, not mine_); dm = damage(a, unevolved(d) if ex else d, m["name"], w, max(ha, .01), max(hd, .01), sa == "brn", .925, {**ba, **{"d_" + k: v for k, v in bd.items()}, **({"d_ill": 1} if sd and sd != "ywn" else {})}) / d.stats["hp"] * far
                if m["recharge"]: dm *= .55
                if ud and dm > 0 and "sound" not in m["flags"] and a.ability != "Infiltrator": out(hit, ud=dm < .25, go=go); out(1 - hit, ha=ha - crash); continue      # the Substitute takes it
                if d.ability == "Disguise" and dm > 0: dm = .125; hidden = True
                else:
                    hidden = False
                    if W["rolls"] and dm > 0:                           # the roll decides whether it faints: play both
                        lo, hi = dm * .85 / .925, dm / .925
                        if R0 is None and lo < hd < hi:
                            c = (hi - hd) / (hi - lo)
                            if p * min(c, 1 - c) > .02: work += [((p * c, *old[1:]), 1, C0, up_), ((p * (1 - c), *old[1:]), 0, C0, up_)]; continue
                        if R0 == 1: dm = max(dm, hd + 1e-6)
                        elif R0 == 0: dm = (lo + hd) / 2
                    if dm >= hd >= .99 and not m["multihit"]:            # Focus Sash or Sturdy, as likely as it is
                        c = cling(d, not mine_)
                        if C0 is None and p * min(c, 1 - c) > .02: work += [((p * c, *old[1:]), R0, True, up_), ((p * (1 - c), *old[1:]), R0, False, up_)]; continue
                        if C0 or C0 is None and c >= .5: dm = hd - .01
                if not dm: out(1., ha=ha - crash, bon=bon - (W["switch"] if mine_ else 0)); continue      # no effect: a pivot stays in, and we gave the turn away as if we had switched
                if mid in BREAKS: bd = {k: v for k, v in bd.items() if k not in ("rf", "ls")}
                hd2 = max(0, hd - dm); dealt = (hd - hd2) * d.stats["hp"] / a.stats["hp"]; ha2, sa2, bon2, ts2 = ha, sa, bon, [tsm, tsf]
                if m["drain"]: ha2 = min(1, ha + dealt * m["drain"][0] / m["drain"][1])
                if m["recoil"] and a.ability not in ("Rock Head", "Magic Guard"): ha2 -= dealt * m["recoil"][0] / m["recoil"][1]
                if tid(a.item or "") == "lifeorb" and a.ability not in ("Magic Guard", "Sheer Force") and dm: ha2 -= .1
                contact = phys; d2 = d; it = tid(d.item or "")
                if it == "sitrusberry" and 0 < hd2 <= .5: hd2 += .25; d2 = X.holding(d, "")
                elif it == "airballoon" or mid == "knockoff" and it: d2 = X.holding(d, "")
                if hidden: d2 = X.busted(d2)
                if dm > 0 and hd2 > 0:
                    for k, v in react(d, m, move_type(a, m, w)).items(): bd[k] = max(-6, min(6, bd.get(k, 0) + v))
                if mid == "knockoff" and d2 is not d and hd2 > 0: bon2 += sg * W["item"]
                if contact and a.ability != "Magic Guard": ha2 -= X.ROUGH.get(d.ability, 0) + (1 / 4 if d.ability == "Aftermath" and hd2 <= 0 else 0) + (1 / 6 if tid(d.item or "") == "rockyhelmet" else 0)
                if m["selfdestruct"]: ha2 = 0
                ba0 = dict(ba)
                for k, v in (m["selfBoost"] or {}).items(): ba[k] = max(-6, min(6, ba.get(k, 0) + (-v if a.ability == "Contrary" else v)))
                if dm and m["cat"] == "Physical" and d.ability == "Toxic Debris":   # hitting Glimmora lays Toxic Spikes on the attacker's side
                    i = 0 if mine_ else 1
                    if ts2[i] < 2: ts2[i] += 1; bon2 -= sg * .07 * (len(mine) if mine_ else S["foe_left"] - 1)
                base = dict(ha=ha2, sa=sa2, bon=bon2, tsm=ts2[0], tsf=ts2[1], hd=hd2, d_=d2, go=go, ex=ex and 0 < hd2 <= .5 and a.ability != "Sheer Force")
                touch = X.CONTACT.get(d.ability) if contact and not sa and not X.immune(X.CONTACT.get(d.ability), a) else None      # Static, Flame Body, Poison Point
                # side effects: [(chance, status, stages, flinch)]
                fx = [(1., sd, None, False)]
                if dm and hd2 > 0 and a.ability != "Sheer Force" and d.ability != "Shield Dust":
                    k = 2 if a.ability == "Serene Grace" else 1; z = X.STATUS_CHANCE.get(mid) or (("psn", .3) if a.ability == "Poison Touch" and contact else None)
                    if z and not sd and not X.immune(z[0], d, None, w, a): q = min(1, k * z[1]); fx = [(1 - q, sd, None, False), (q, z[0], None, False)]
                    q = min(1, k * X.FLINCH.get(mid, 0)) if pos == 0 and len(acts) > 1 and d.ability != "Inner Focus" else 0
                    if q: fx = [(c * e, s, b, f) for c, s, b, _ in fx for e, f in ((q, True), (1 - q, False))]
                    if mid in X.DROP and d.ability not in ("Clear Body", "White Smoke", "Full Metal Body"):
                        ch, q = X.DROP[mid]; q = min(1, k * q); low = {**bd, **{s: max(-6, bd.get(s, 0) + v) for s, v in ch.items()}}; fx = [(c * e, s, b, f) for c, s, _, f in fx for e, b in ((q, low), (1 - q, None))]
                if dm and mid in X.RAISE and a.ability != "Sheer Force":
                    ch, q = X.RAISE[mid]
                    if q >= .5:
                        for k, v in ch.items(): ba[k] = min(6, ba.get(k, 0) + v)
                for c, s, b, f in fx:
                    if touch: out(hit * c * .3, sd=s, bd_=b, fl=f, **{**base, "sa": touch}); c *= .7
                    out(hit * c, sd=s, bd_=b, fl=f, **base)
                ba = ba0; out(1 - hit, ha=ha - crash)
            states = nxt
        v = 0.; gone = max(0, W["switch"]) if kind == "switch" else 0; first = ("me" if acts[0][2] else "foe") if len(acts) > 1 else None
        lock = what if kind == "move" and X.choice(x) else None
        for p, (hx, bx, sx, x_, ux, _, ox, ax), (hy, by, sy, y_, uy, _, oy, ay), bon, _, w, wt, tsm, tsf in tidy(states) if deep else states:
            n1, n2 = (nx if ox is None else 0) + (sx == "tox"), (ny if oy is None else 0) + (sy == "tox")
            if hx > 0 and hy > 0:                                       # end of the turn: poison, burn, Leftovers, Poison Heal
                (hx, sx), (hy, sy) = X.end_turn(x_, hx, sx, nx if ox is None else 0, w), X.end_turn(y_, hy, sy, ny if oy is None else 0, w)
                if sx == "ywn" and kind == "move" and x_.name == act and ox is None and S["st_me"].get(act) == "ywn": sx = "slp"      # Yawn: asleep at the end of the next turn, unless it leaves
                if sy == "ywn" and ok != "switch" and y_.name == foe.name and oy is None and S["st_foe"].get(fa) == "ywn": sy = "slp"
            lk = lock if x_.name == x.name and X.choice(x_) else None; z = leaf(x_, hx, dict(bx), sx, n1, y_, hy, dict(by), sy, n2, w if wt > 1 else None, wt - 1, tsm, tsf, lk, ox, oy, ax, ay)
            if deep and hx > 0 and hy > 0 and p * probs.get((ok, ow), 1.) > .012: z += W["deep"] * (follow(kind, what, ok, ow, x_, hx, dict(bx), sx, n1, y_, hy, dict(by), sy, n2, w if wt > 1 else None, wt - 1 if wt > 1 else 0, tsm, tsf, lk, ox, oy, ax, ay, ux, uy, first) - W["ahead"] - z)      # `ahead`: one more turn always looks this much better, measured on 13580 positions
            v += p * (z + bon)
        # material that is not on the field: only the switched-out ones differ between options
        if kind == "switch": v += mat(S["me"][act]) - mat(S["me"][xn]) - gone
        if ok == "switch": v -= mat(F["hp"]) - mat(next(q[1] for q in foe_bench if q[0].name == y.name))
        return v
    def tidy(states):
        """merge outcomes that are the same up to 5% HP"""
        m = {}
        for s in states:
            a, b = s[1], s[2]; k = (rnd(a[0]), *a[1:3], a[3], *a[4:], rnd(b[0]), *b[1:3], b[3], *b[4:], *s[5:]); m.setdefault(k, []).append(s)
        return [(sum(s[0] for s in g), *max(g, key=lambda s: s[0])[1:3], sum(s[0] * s[3] for s in g) / sum(s[0] for s in g), *g[0][4:]) for g in m.values()]
    moves = list(me.moves)
    if X.choice(me) and S["my_last"] in moves: moves = [S["my_last"]]
    moves = [m for m in moves if m not in S.get("disabled", ())] or moves
    moves = [m for m in moves if S["used_me"].get(act, {}).get(m, 0) < MOVES[tid(m)]["pp"]] or moves      # no uses left
    if S["enc_foe"]: moves = [m for m in moves if tid(m) != "encore"] or moves      # a second Encore always fails, also if they switch
    if upx: moves = [S["up_me"]]
    opts = [("move", m) for m in moves] + [("switch", n) for n in mine if not upx]
    def value(k, w, deep=False):
        if deep: return sum(p * one(k, w, ok, ow, bring.get(w) if k == "move" and bring else None, True) for (ok, ow), p in probs.items())
        if k == "move" and tid(w) in X.PIVOT and mine:                  # a pivot is as good as the best one we can bring in
            v, n = max((sum(p * one(k, w, ok, ow, n) for (ok, ow), p in probs.items()), n) for n in mine)
            if bring is not None: bring[w] = n
            return v
        return sum(p * one(k, w, ok, ow) for (ok, ow), p in probs.items())
    raw_value = value
    def value(k, w, deep=False):                                        # healing back to the same position again and again: they have more attacks than we have heals
        m = MOVES[tid(w)] if k == "move" else None; n = 0 if not m or m["cat"] != "Status" else S["loop"] if m["heal"] else S["stuck"] if m["boosts"] and m["target"] in SELF else 0
        return raw_value(k, w, deep) - W["loop"] * n
    if deep and bring is None: bring = {}
    res = sorted(((value(k, w), k, w) for k, w in opts), key=lambda q: -q[0])
    if deep and len(res) > 1:                                           # the best few are played one turn further; the others keep their distance
        top = [q for q in res[:W["wide"]] if q[0] > res[0][0] - W["near"]]; new = [(value(k, w, True), k, w) for _, k, w in top]; d = sum(a[0] - b[0] for a, b in zip(new, top)) / len(top); low = min(q[0] for q in new)
        res = sorted(new + [(min(v + d, low - .01), k, w) for v, k, w in res[len(top):]], key=lambda q: -q[0])
    return res, probs, cats

@lru_cache(maxsize=100000)
def _table(a, d, w, ha, hd, b): return tuple(move_table(a, d, w, ha, hd, boosts=dict(b)))

def hits(S):
    """what each of our moves does to the Pokemon in front of us now: [(move, lowest, highest)], fractions of its max HP"""
    S = {**extras(), **S}; x = X.retyped(S["sets"][S["active"]], S["ty_me"]); f = S["foe_active"]; F = S["foe"][f]; y = X.retyped(learned(S, f, foe_mon(foe_form(f, F["mega"]), tuple(sorted(F["rev"])), S["it_foe"].get(f), S["ab_foe"].get(f))), S["ty_foe"])
    w = WEATHER[x.ability] if x.mega and S["me_mega"] is None and x.ability in WEATHER else S["wx"]; b = {**S["b_me"], **{"d_" + k: v for k, v in {**S["b_foe"], **lasting(S, "foe", f, y)}.items()}, **({"d_ill": 1} if S["st_foe"].get(f) not in (None, "", "ywn") else {}), **{k: v for k, v in lasting(S, "me").items() if k == "fallen"}}
    r = lambda m, z: damage(x, y, m, w, max(.01, S["me"][S["active"]]), max(.01, F["hp"]), S["st_me"].get(S["active"]) == "brn", z, b) / y.stats["hp"]
    return [(m, r(m, .85), r(m, 1.)) for m in x.moves if MOVES[tid(m)]["cat"] != "Status"]

def as_human(S, md, moves, bench):
    """what an average player would do in our place: {("move", name) or ("switch", name): probability}, for simulations"""
    S = {**extras(), **S}; a, fa = S["active"], S["foe_active"]; f = foe_form(fa, S["foe"][fa]["mega"]); L = S["log"].lag["me"]; prev = "entry" if S["my_entry"] and not (L and L[-1] == 3) or not L else R.PREV[(1, 2, 2, 3)[L[-1]]]
    real = S["sets"][a]; hist = [0, 0, 0, 0]
    for (side, x, _), ks in S["log"].face.items():
        if side == "me" and x == real.base:
            for k in ks: hist[(0, 1, 1, 2)[k]] += 1
    pr, *_ = md.predict(real.name, f, 100 * S["me"][a], 100 * S["foe"][fa]["hp"], prev, tuple(real.moves), tuple(sorted(S["foe"][fa]["rev"])), {n: 1. for n in bench}, None, S["my_last"], hist, S["log"].see("me", "foe", real.name, f), S["last"], {n: 100 * h for n, h in S["me"].items()}, (sum(h <= 0 for h in S["me"].values()), 3 - S["foe_left"]))
    base = {species(n)["base"]: n for n in bench}; out = {}
    for (k, w), p in pr.items():
        if k == "switch" and species(w)["base"] in base: out["switch", base[species(w)["base"]]] = p
        elif k != "switch" and tid(w) in moves: out["move", w] = p
    return out

def extras():
    """what `decide` also uses when the session knows it"""
    return dict(wx=None, wxt=0, spikes_me=0, spikes_foe=0, tspikes_me=0, tspikes_foe=0, sub_me=False, sub_foe=False, prot_me=False, prot_foe=False, ty_me=None, ty_foe=None, tox_me=0, tox_foe=0, me_mega=None, hist={}, it_foe={},
                up_me=None, up_foe=None, tr=0, tw_me=0, tw_foe=0, spd={}, nochoice=set(), my_rev={}, enc_foe=None, log=None, scr_me={}, scr_foe={}, hit={}, ab_foe={}, nap={}, used_me={}, used_foe={}, loop=0, stuck=0)      # two-turn moves under way, Trick Room and Tailwind turns, Speed evidence per Pokemon, those that cannot hold a Choice item

def poison_cost(m, st):
    """poison keeps costing HP after this duel; Poison Heal turns it into a gift"""
    return 0. if st not in X.POISON or m.ability == "Magic Guard" else -.1 if m.ability == "Poison Heal" else .1

def send_in(S):
    """best replacement after a faint (or a pivot move)"""
    S = {**extras(), **S}; F = S["foe"][S["foe_active"]]; alive = F["hp"] > 0; y = X.retyped(learned(S, S["foe_active"], foe_mon(foe_form(S["foe_active"], F["mega"]), tuple(sorted(F["rev"])), S["it_foe"].get(S["foe_active"]), S["ab_foe"].get(S["foe_active"]))), S["ty_foe"]); out = []; st = lambda s: s if s in ("brn", "par", "psn", "tox") else ""
    for n, h in S["me"].items():
        if h <= 0 or n == S["active"]: continue
        m = S["sets"][n]; h, sx, _ = X.enter_hazards(m, h, S["st_me"].get(n, ""), S["rocks_me"], S["spikes_me"], S["tspikes_me"], effectiveness)
        if h <= 0: out.append((-1., n)); continue
        w = X.entry_weather(m, S["me_mega"] == n); w, wt = (w, 5) if w else (S["wx"], S["wxt"] or 99); KM = key(lasting(S, "me"))
        if alive: v = outlook(m, y, rnd(h), rnd(F["hp"]), KM, key({**S["b_foe"], **lasting(S, "foe", S["foe_active"], y)}), st(sx), st(S["st_foe"].get(S["foe_active"], "")), False, w, wt, 0, min(6, S["tox_foe"]), None, S["tr"])
        else: v = float(np.mean([outlook(m, foe_mon(foe_form(q, None)), rnd(h), 1., KM, key(screens(S, "foe")), st(sx)) for q in S["unseen"] or [S["foe_active"]]]))
        out.append((v, n))
    return sorted(out, reverse=True)

def choose_three(team, opp, effects=None):
    """[(probability, [lead, second, third])] against the six in preview, with what our own results taught us"""
    M = Meta.__new__(Meta); M.cands = team; best, D = M.best_picks(list(range(6)), opp, effects); names = [m.name for m in team]; out = []
    for p, trio in best:
        ix = [names.index(n) for n in trio]; ix.sort(key=lambda i: -(D[i].mean() + W["lead"] * D[i].min())); out.append((p, [names[i] for i in ix]))
    return out

# ---------------------------------------------------------------- session
HELP = """Type each turn as:   our action / their action / our HP  their HP   [/ extras]
   Moonblast / Earthquake / 62 35
   switch Dragonite / Stealth Rock / 100 100
   Flower Trick / switch Primarina / 100 48          HP is always of whoever is active at the END of the turn, in %
   Pyro Ball / - / 80 0                              '-' = did not act (fainted first, flinched, asleep)
Extras (comma separated):  opp mega,  me nomega (we did NOT Mega Evolve),  opp atk+2,  me spe-1,  opp brn | par | psn | tox (badly poisoned) | slp | frz | ok,  me tox,
   wx sun | rain | sand | snow | none,  tspikes me 2,  spikes opp 1,  sub opp on | off,  screens opp on | none,
   first me | first opp (who moved first: teaches the tool how fast they are),  tr on | off (Trick Room),  tw me on | tw opp off (Tailwind),
   opp enc none (our Encore ended or failed),\n   me missed | opp missed,  me crit | opp crit (critical hit),  opp ate | me ate (Sitrus Berry eaten),  opp ywn (drowsy)
   opp item Leftovers,  me item none (used or knocked off),  rocks me gone,
   in Dragonite (we pivoted or were forced out, also right after coming in: Emergency Exit, Eject Button),  opp in Heatran,  out 45 / opp out 45 (HP of the one that left; the turn's HP is the newcomer's)
Two-turn moves (Dig, Fly, Phantom Force, Dive, Bounce): type the move in both turns. If the tool got it wrong: charge opp none
After a KO the tool asks who comes in. Other commands: undo, state, help, win, loss, quit (keeps the match)."""

class Session:
    def __init__(self, opp=None):
        self.f = DATA / "live.json"; self.S = None; self.obs = []
        self.d = dict(opp=[plain(o) for o in opp], picks=None, lines=[], start=int(time.time())) if opp else json.loads(self.f.read_text(encoding="utf-8"))
        self.team = load_team(); self.byname = {}
        for m in self.team: self.byname[tid(m.name)] = self.byname[tid(m.base)] = self.byname[tid(plain(m.name))] = m
    def save(self): self.f.write_text(json.dumps(self.d), encoding="utf-8")
    def ours(self, n):
        m = self.byname.get(tid(n))
        if not m: raise ValueError(f"'{n}' is not on our team")
        if self.d["picks"] and m.name not in self.d["picks"]: raise ValueError(f"{m.name} was not picked for this match")
        return m.name
    def theirs(self, n):
        n = plain(n); b = species(n)["base"]
        for o in self.d["opp"]:
            if o == n or species(o)["base"] == b: return o
        raise ValueError(f"'{n}' is not in their team: {', '.join(self.d['opp'])}")
    def run(self):
        """rebuild everything from the typed lines -> state, model updated with this match, observations"""
        self.md = B.load(); self.obs = []; S = self.S = None
        for i, ln in enumerate(self.d["lines"]): self._apply(ln)
        return self.S
    def say(self, ln):
        self.d["lines"].append(ln)
        try: self.run()
        except (ValueError, KeyError, IndexError, StopIteration) as e:
            self.d["lines"].pop(); self.run(); raise ValueError(str(e).strip('"'))
        self.save()
    def undo(self):
        if self.d["lines"]: self.d["lines"].pop()
        self.run(); self.save()
    def _enter_foe(self, n, S):
        n = self.theirs(n)
        if n not in S["foe"]:
            if len(S["foe"]) >= 3: raise ValueError(f"They already showed 3 Pokemon: {', '.join(S['foe'])}")
            S["foe"][n] = dict(hp=1., rev=set(), mega=False if S["foe_mega_used"] else None)
        if S["foe"][n]["hp"] <= 0: raise ValueError(f"{n} has already fainted")
        self._arrive(S, "foe", n)
        S["foe_active"], S["b_foe"], S["last"], S["foe_entry"] = n, {}, None, True; self._weather(S, X.entry_weather(self._foe(S), S["foe"][n]["mega"] is True)); S["unseen"] = [o for o in self.d["opp"] if o not in S["foe"]] if len(S["foe"]) < 3 else []
        if S["active"] and X.entry_ability(self._foe(S), S["foe"][n]["mega"] is True) == "Intimidate" and S["sets"][S["active"]].ability not in NO_INTIM:
            S["b_me"]["atk"] = max(-6, S["b_me"].get("atk", 0) - 1)
            if species(n)["abilities"] != ["Intimidate"]: S["notes"].append(f"Assumed {n} has Intimidate: our Attack dropped by 1. If the game did not show it, add atk+1")
    def _enter_me(self, n, S):
        n = self.ours(n)
        if S["me"][n] <= 0: raise ValueError(f"{n} has already fainted")
        self._arrive(S, "me", n); self._weather(S, X.entry_weather(S["sets"][n], S["me_mega"] == n))
        S["active"], S["b_me"], S["my_last"], S["my_entry"] = n, {}, None, True
        if S["foe_active"] and S["sets"][n].ability == "Intimidate" and foe_mon(foe_form(S["foe_active"], None)).ability not in NO_INTIM: S["b_foe"]["atk"] = S["b_foe"].get("atk", 0) - 1
    @staticmethod
    def _foe(S, n=None): n = n or S["foe_active"]; return foe_mon(foe_form(n, S["foe"][n]["mega"]), (), S["it_foe"].get(n), S["ab_foe"].get(n))
    def _item(self, S, side, n, item, note=None):
        """n now holds `item` ('' = nothing)"""
        if side == "me": S["sets"][n] = X.holding(S["sets"][n], item)
        else:
            if n in S["foe"] and {tid(item or ""), tid(self._foe(S, n).item or "")} & {"assaultvest", "choiceband", "choicespecs", "lifeorb"} and tid(item or "") != tid(self._foe(S, n).item or ""): S["hit"].pop(n, None)      # the hits were compared with another item
            S["it_foe"][n] = item
        if note: S["notes"].append(note)
    @staticmethod
    def _weather(S, w):
        if w: S["wx"], S["wxt"] = w, 5
    def _arrive(self, S, side, n):
        """a newcomer: volatile effects end, Toxic Spikes may poison it"""
        for k, v in (("sub_", False), ("prot_", False), ("ty_", None), ("tox_", 0), ("up_", None)): S[k + side] = v
        m = S["sets"][n] if side == "me" else self._foe(S, n); st = S["st_" + side]
        for q in [q for q, z in st.items() if z == "ywn"]: st[q] = ""     # leaving cures the drowsiness
        old = st.get(n, "")
        h0 = S["me"][n] if side == "me" else S["foe"][n]["hp"]; h, new, S["tspikes_" + side] = X.enter_hazards(m, h0, old, S["rocks_" + side], S["spikes_" + side], S["tspikes_" + side], effectiveness)
        if h < h0:                                                      # the HP typed at the end of the turn replaces this; after a KO nobody types it
            h = max(h, .01)
            if side == "me": S["me"][n] = h
            else: S["foe"][n]["hp"] = h
            S["notes"].append(f"{n} lost {100 * (h0 - h):.0f}% to {' and '.join(t for t, on in (('Stealth Rock', S['rocks_' + side]), ('Spikes', S['spikes_' + side])) if on)} when it came in" + (" and may have fainted: if so, choose Did not act and 0 HP" if h <= .01 else ""))
        if new != old: st[n] = new; S["notes"].append(f"{n} was poisoned by Toxic Spikes")
    def _side_effects(self, S, a, o, hx, hy, me0, fa, who=("me", "foe")):
        """what the moves of this turn leave behind: hazards, weather, Substitute, Protect, Libero, sure statuses. The HP you typed already has the damage"""
        act = {"me": a, "foe": o}; guard = {k: bool(t) and tid(t["name"]) in X.PROTECT for k, t in act.items()}
        same = {"me": S["active"] == me0, "foe": S["foe_active"] == fa}; hp0 = {"me": S["me"][S["active"]], "foe": S["foe"][S["foe_active"]]["hp"]}; hp1 = {"me": hx, "foe": hy}
        mon = lambda k: X.retyped(S["sets"][S["active"]], S["ty_me"]) if k == "me" else X.retyped(self._foe(S), S["ty_foe"])
        name = lambda k: S["active" if k == "me" else "foe_active"]; start = {"me": S["sets"][me0], "foe": self._foe(S, fa)}
        for k in who:                                                   # types change before anything else is worked out
            if act[k] and same[k] and not S["ty_" + k]:
                t = X.type_after(start[k], act[k]["name"], S["wx"])
                if t and [t] != start[k].sp["types"]: S["ty_" + k] = t; S["notes"].append(f"{name(k)} is now a pure {t} type ({start[k].ability}) until it leaves")
        for k, f in (("me", "foe"), ("foe", "me")):
            if k not in who: continue
            m = act[k]
            if not m: S["prot_" + k] = False; continue
            mid = tid(m["name"]); hurt = hp1[f] < hp0[f] - .004; d = mon(f)
            if mid == "toxicspikes" and d.ability != "Magic Bounce": S["tspikes_" + f] = min(2, S["tspikes_" + f] + 1)
            elif mid == "spikes" and d.ability != "Magic Bounce": S["spikes_" + f] = min(3, S["spikes_" + f] + 1)
            elif mid in X.WEATHER_MOVE: self._weather(S, X.WEATHER_MOVE[mid])
            elif mid in SCREEN and (mid != "auroraveil" or S["wx"] == "Snow"):
                n = 8 if tid(start[k].item or "") == "lightclay" or k == "foe" and S["it_foe"].get(fa) is None else 5      # theirs: 116 of the 155 that ran out in replays lasted 8 turns
                for q in SCREEN[mid]: S["scr_" + k][q] = S["scr_" + k].get(q, 0) or n
            if mid == "defog" or mid in BREAKS and hurt: S["scr_" + f] = {}
            elif mid == "substitute" and same[k] and hp1[k] > 0: S["sub_" + k] = True
            if mid in X.SPIN and (hurt or mid == "tidyup") or mid == "defog":
                for z in ("me", "foe") if mid in ("defog", "tidyup") else (k,): S["rocks_" + z] = False; S["spikes_" + z] = S["tspikes_" + z] = 0
            if m["cat"] == "Physical" and hurt and d.ability == "Toxic Debris" and S["tspikes_" + k] < 2:
                S["tspikes_" + k] += 1; S["notes"].append(f"Hitting {name(f)} laid Toxic Spikes on {'our' if k == 'me' else 'their'} side (Toxic Debris)")
            if S["sub_" + f] and act[f] is not None and tid(act[f]["name"]) == "substitute": pass      # just made it: we cannot know if it broke, assume it stands
            elif S["sub_" + f] and m["cat"] != "Status" and not guard[f] and (hurt or damage(start[k], d, m["name"], S["wx"]) / d.stats["hp"] >= .25): S["sub_" + f] = False
            if hp1[f] > 0 and not S["st_" + f].get(name(f)) and not guard[f] and not S["sub_" + f]:
                z = X.STATUS_MOVE.get(mid) if m["acc"] >= 75 and mid != "yawn" else X.STATUS_CHANCE[mid][0] if hurt and X.STATUS_CHANCE.get(mid, ("", 0))[1] >= 1 else None
                if z and not X.immune(z, d, m, S["wx"], start[k]): S["st_" + f][name(f)] = z; S["notes"].append(f"Assumed {name(f)} got {STATUS_NAME[z]} from {m['name']}. If not, undo and choose Healthy")
            if mid == "yawn" and hp1[f] > 0 and not S["st_" + f].get(name(f)) and not guard[f] and not S["sub_" + f] and not X.immune("slp", d, m, S["wx"], start[k]):
                S["st_" + f][name(f)] = "ywn"; S["notes"].append(f"{name(f)} is drowsy (Yawn): it falls asleep at the end of the next turn, unless it leaves")
            S["prot_" + k] = guard[k] and same[k]
            it = tid(d.item or "")
            if not hurt or not it or d.mega: continue
            if mid == "knockoff": self._item(S, f, name(f), "", f"{name(f)} lost its {d.item} (Knock Off)")
            elif it == "airballoon": self._item(S, f, name(f), "")
            elif it == "sitrusberry" and hp1[f] > 0:                    # eaten at 50% or less: does the drop look like the damage alone, or like the damage and a 25% heal?
                y = start[k]; drop = hp0[f] - hp1[f]; e = min(damage(y, d, m["name"], S["wx"], boosts={**S["b_" + k], **{"d_" + s: v for s, v in {**S["b_" + f], **lasting(S, f, name(f), d)}.items()}}) / d.stats["hp"], hp0[f])
                if hp1[f] <= .5 or hp1[f] <= .75 and hp0[f] - drop - .25 <= .5 and abs(e - drop - .25) < abs(e - drop): self._item(S, f, name(f), "", f"Assumed {name(f)} ate its Sitrus Berry" if hp1[f] >= .25 else f"{name(f)} holds no Sitrus Berry: it would have eaten it")
    def _foe_items(self, S, a, o, h0, h1, before):
        """what a turn without damage from us, or two different moves, say about the item of the Pokemon in front of us"""
        n = S["foe_active"]; m = self._foe(S); it = tid(m.item or ""); d = h1 - h0; st = S["st_foe"].get(n, "")
        if before and o and before != o["name"]: S["nochoice"].add(n)
        if before and o and before != o["name"] and it.startswith("choice"): self._item(S, "foe", n, "", f"{n} used two different moves: it does not hold a {m.item}")
        guard = o is not None and tid(o["name"]) in X.PROTECT; quiet = guard or a is None or a["cat"] == "Status"
        if m.mega or not quiet or h1 <= 0 or h0 >= .97 or o and (o["heal"] or o["drain"] or tid(o["name"]) in ("rest", "strengthsap", "painsplit", "wish", "substitute")): return
        if .03 <= d <= .095 and it != "leftovers" and not st: self._item(S, "foe", n, "Leftovers", f"{n} got {100 * d:.0f}% back for free: it holds Leftovers. It gains HP every turn, also behind Protect")
        elif .095 < d <= .2 and "Poison Heal" in species(n)["abilities"]:
            if it != "toxicorb" or st not in X.POISON: S["notes"].append(f"{n} heals {100 * d:.0f}% per turn: Poison Heal")
            self._item(S, "foe", n, "Toxic Orb"); S["st_foe"][n] = "tox"
        elif abs(d) < .02 and it == "leftovers" and not st: self._item(S, "foe", n, "")
    def _apply(self, ln):
        S = self.S; q = [x.strip() for x in ln.split("/")]
        if S is None:                                                   # "start / our lead / their lead"
            self.S = S = dict(me={n: 1. for n in self.d["picks"]}, sets={m.name: m for m in self.team if m.name in self.d["picks"]}, active=None, foe={}, foe_active=None,
                unseen=list(self.d["opp"]), foe_left=3, b_me={}, b_foe={}, st_me={}, st_foe={}, prev="entry", last=None, my_last=None, my_entry=True, foe_entry=True,
                rocks_me=False, rocks_foe=False, foe_mega_used=False, need=None, **{**extras(), "hist": {}, "it_foe": {}, "ab_foe": {}, "nap": {}, "hit": {}, "used_me": {}, "used_foe": {}, "scr_me": {}, "scr_foe": {}, "spd": {}, "nochoice": set(), "my_rev": {}, "log": R.Log()}, notes=[], stall=[])
            self._enter_me(q[1], S); self._enter_foe(q[2], S); S["wx"] = None
            for m in sorted((S["sets"][S["active"]], self._foe(S)), key=lambda m: -m.stats["spe"]): self._weather(S, X.entry_weather(m, False))      # the slower one sets it last
            return
        if q[0] == "in":                                       # replacements after KOs: "in / ours or - / theirs or -", and "opp in Heatran, opp out 40" if that one left at once (Emergency Exit after Stealth Rock)
            if S["need"] is None: raise ValueError("Nobody needs to be replaced")
            if len(q) < 3: raise ValueError("Both fainted: type ours / theirs, e.g. Mimikyu / Latios")
            for k, side in ((0, "me"), (1, "foe")):
                if S["need"][k] and q[1 + k] in ("", "-"): raise ValueError("Say who comes in")
            if S["need"][0]: self._enter_me(q[1], S)
            if S["need"][1]: self._enter_foe(q[2], S); S["prev"] = "entry"
            into, left, rest = self._left([e.strip() for e in ",".join(q[3:]).split(",") if e.strip()])
            if rest: raise ValueError(f"I don't understand '{rest[0]}'")
            for k, n in into.items():
                if not S["need"][k == "foe"]: raise ValueError(f"{'Ours' if k == 'me' else 'Theirs'} did not come in now")
                if k == "me": S["me"][S["active"]] = left.get(k, S["me"][S["active"]]); self._enter_me(n, S)
                else: f = S["foe"][S["foe_active"]]; f["hp"] = left.get(k, f["hp"]); self._enter_foe(n, S)
            S["need"] = None; return
        if S["need"]: raise ValueError("First say who comes in after the KO")
        if len(q) < 3: raise ValueError("Use: our action / their action / our HP  their HP")
        a, o, hps = q[0], q[1], q[2].replace("%", "").replace(",", " ").split(); ext = [e.strip() for e in ",".join(q[3:]).split(",") if e.strip()]
        if len(hps) != 2: raise ValueError("Give two HP numbers: ours, then theirs")
        hx, hy = (float(h) / 100 for h in hps); self.gap = {}
        if not (0 <= hx <= 1 and 0 <= hy <= 1): raise ValueError("HP must be between 0 and 100")
        TOLD = {"memissed": "me miss", "oppmissed": "opp miss", "mecrit": "me crit", "oppcrit": "opp crit", "meate": "me ate", "oppate": "opp ate"}; flag = {TOLD[tid(e)] for e in ext if tid(e) in TOLD}
        ext = [f"{e.split()[0]} item none" if tid(e) in ("meate", "oppate") else e for e in ext if tid(e) not in TOLD or tid(e) in ("meate", "oppate")]
        pre = self._before(S); fa = S["foe_active"]; F = S["foe"][fa]; me0 = S["active"]; S["notes"] = []; mega = []; was = S["last"]
        t0 = {**{k: S[k] for k in ("wx", "tr", "tw_me", "tw_foe", "up_me", "up_foe")}, "b_me": dict(S["b_me"]), "b_foe": dict(S["b_foe"]), "st_me": S["st_me"].get(me0, ""), "st_foe": S["st_foe"].get(fa, ""), "item": S["it_foe"].get(fa)}
        def mv(t):
            if tid(t) not in MOVES:
                import difflib; raise ValueError(f"Unknown move '{t}'. Close: {[MOVES[k]['name'] for k in difflib.get_close_matches(tid(t), MOVES, 3)]}")
            return MOVES[tid(t)]
        sw = lambda t: t.lower().startswith(("switch ", "switch:"))
        if any(tid(e) == "oppmega" for e in ext): F["mega"] = True; S["foe_mega_used"] = True; mega.append(self._foe(S))
        elif not sw(o) and o not in ("-", "") and F["mega"] is None and species(foe_form(fa, None))["mega"]: F["mega"] = False      # acted without Mega Evolving
        if S["foe_mega_used"]:
            for n, f in S["foe"].items():
                if f["mega"] is None: f["mega"] = False
        asleep = []
        for k, n, t in (("me", me0, a), ("foe", fa, o)):               # asleep: did it wake up?
            st = S["st_" + k].get(n, "")
            if st not in X.ASLEEP or sw(t): continue
            z = mv(t) if t not in ("-", "") else None; lost = S["nap"].get((k, n), 0); there = "foe" if k == "me" else "me"; h0 = S["me"][me0] if there == "me" else F["hp"]; h1 = hx if there == "me" else hy
            swapped = sw(o if k == "me" else a); ok_ = z and tid(z["name"]) not in ("sleeptalk", "snore") and (lost > 0 or st == "frz") and (z["cat"] == "Status" or swapped or h1 < h0 - .004 or lost >= 2)
            if ok_: S["st_" + k][n] = ""; S["nap"].pop((k, n), None); S["notes"].append(f"{n} woke up: it used {z['name']}")
            else:
                S["nap"][k, n] = lost + 1; asleep.append(k)
                if z: S["notes"].append(f"{n} was asleep, so {z['name']} is not counted. If it acted, add: {'me' if k == 'me' else 'opp'} ok")
        told = None
        # learn from what they did, using the state BEFORE the turn
        if "foe" in asleep: o = "-"
        if "me" in asleep: a = "-"
        if o not in ("-", "") and not (S["up_foe"] and tid(o) == tid(S["up_foe"])):      # the second half of a two-turn move is not a choice
            form = foe_form(fa, F["mega"]); bench = {foe_form(n, f["mega"]): 1. for n, f in S["foe"].items() if n != fa and f["hp"] > 0}; slots = S["foe_left"] - 1 - len(bench)
            for n in S["unseen"]:
                if slots > 0: bench[foe_form(n, None)] = min(1, slots / len(S["unseen"]))
            if sw(o): cat, what = "switch", foe_form(self.theirs(o[7:]), None)
            else: m = mv(o); cat, what = ("status" if m["cat"] == "Status" else "attack"), m["name"]
            f = dict(st=B.state(form, S["sets"][me0].name, 100 * F["hp"], 100 * S["me"][me0], S["prev"], tuple(sorted(F["rev"])), tuple(sorted(S["my_rev"].get(me0, ())))), actor=form, foe=S["sets"][me0].name, bench=bench, cat=cat, what=what)
            f["w"] = importance(self.d.get("score")); self.obs.append(f); self.md.add(f, f["w"]); S["prev"] = cat; B.remember(S["hist"].setdefault(fa, [0, 0, 0, 0]), cat); told = (form, R.kind(cat, what))
        me_in = foe_in = False; form = foe_form(fa, F["mega"])
        if a not in ("-", "") and not (S["up_me"] and tid(a) == tid(S["up_me"])): S["log"].add("me", me0, form, 3 if sw(a) else R.kind("status" if mv(a)["cat"] == "Status" else "attack", a))
        if told: S["log"].add("foe", told[0], me0, told[1])
        S["log"].turn += 1
        if sw(a): self._enter_me(a[7:], S); me_in = True
        elif a not in ("-", ""):
            m = mv(a)
            if m["name"] not in S["sets"][me0].moves: raise ValueError(f"{me0} does not have {m['name']}: {', '.join(S['sets'][me0].moves)}")
            S["my_last"] = m["name"]; S["my_rev"].setdefault(me0, set()).add(m["name"])
            if S["sets"][me0].mega and S["me_mega"] is None and not any(tid(e) == "menomega" for e in ext): S["me_mega"] = me0; mega.append(S["sets"][me0])      # we Mega Evolve with the first move unless told otherwise
        if any(tid(e) == "memega" for e in ext):
            if not S["sets"][me0].mega: raise ValueError(f"{me0} cannot Mega Evolve")
            if S["me_mega"] not in (None, me0): raise ValueError(f"{S['me_mega']} already Mega Evolved")
            if S["me_mega"] is None: mega.append(S["sets"][me0])
            S["me_mega"] = me0
        if sw(o): self._enter_foe(o[7:], S); foe_in = True
        elif o not in ("-", ""): F["rev"].add(mv(o)["name"]); S["last"] = mv(o)["name"]
        for m in sorted(mega, key=lambda m: -m.stats["spe"]): self._weather(S, WEATHER.get(m.ability))      # Drought and co. on Mega Evolution
        did = lambda t: None if t in ("-", "") or sw(t) else mv(t)
        start = {"me": S["me"][S["active"]], "foe": S["foe"][S["foe_active"]]["hp"]}      # HP when the attacks begin: after a switch and the hazards
        # somebody left in the middle of the turn (U-turn, Roar...): the typed HP is the newcomer's, 'out' is what the other one kept
        into, left, ext = self._left(ext); now = {"me": hx, "foe": hy}; late = []; foe0 = F["hp"]; quit_ = {}
        for k, n in into.items():
            old, n = (S["active"], self.ours(n)) if k == "me" else (S["foe_active"], self.theirs(n)); quit_[k] = old      # not always the one that started the turn: Golisopod can come in, be hit and leave again
            bag = S["me"] if k == "me" else {q: v["hp"] for q, v in S["foe"].items()}; h0 = bag[old]; into[k] = n
            if n == old: raise ValueError(f"{n} was already there")
            left.setdefault(k, h0); m = S["sets"][n] if k == "me" else foe_mon(foe_form(n, None), (), S["it_foe"].get(n), S["ab_foe"].get(n))
            h = X.enter_hazards(m, bag.get(n, 1.), "x", S["rocks_" + k], S["spikes_" + k], S["tspikes_" + k], effectiveness)[0]
            self.gap[k] = h0 - left[k]
            if left[k] >= h0 - .004 and now[k] < h - .03: late.append("foe" if k == "me" else "me")      # the newcomer took the hit: that move came after the change
        begun = self._two_turns(S, {"me": did(a), "foe": did(o)}, t0, now, me0, fa, into)
        hp_first = [left[k] if k in into else now[k] for k in ("me", "foe")]
        self._side_effects(S, did(a) if "me" not in begun and "me miss" not in flag else None, did(o) if "foe" not in begun and "opp miss" not in flag else None, *hp_first, me0, fa, [k for k in ("me", "foe") if k not in late])
        for t, side, foe_side in ((a, "me", "foe"), (o, "foe", "me")):   # known side effects
            if t in ("-", "") or sw(t): continue
            m = mv(t); own, opp = S["b_" + side], S["b_" + foe_side]
            missed = ("me" if side == "me" else "opp") + " miss" in flag
            if m["selfBoost"]:                                          # Draco Meteor...: only when it hits something
                d = X.retyped(S["sets"][S["active"]], S["ty_me"]) if foe_side == "me" else X.retyped(self._foe(S), S["ty_foe"]); u = S["sets"][me0] if side == "me" else self._foe(S, fa); there = did(o if side == "me" else a)
                none = damage(u, d, m["name"], t0["wx"]) <= 0 or there and tid(there["name"]) in X.PROTECT
                blank = foe_side not in into and not S["sub_" + foe_side] and now[foe_side] >= start[foe_side] - .004 and now[foe_side] > 0 and not (there and (there["heal"] or there["drain"])) and did(t) and side not in begun
                if not (none or missed or blank):
                    for k, v in m["selfBoost"].items(): own[k] = max(-6, min(6, own.get(k, 0) + v))
                elif not none and not missed: S["notes"].append(f"{m['name']} took no HP, so it missed and changed no stats. If it hit, add: {'me' if side == 'me' else 'opp'} " + " ".join(f"{k}{v:+d}" for k, v in m["selfBoost"].items()))
            if m["cat"] == "Status" and m["boosts"] and not missed:
                tgt = own if m["target"] in SELF else opp
                for k, v in m["boosts"].items(): tgt[k] = max(-6, min(6, tgt.get(k, 0) + v))
            if tid(m["name"]) == "stealthrock": S["rocks_" + foe_side] = True
            elif tid(m["name"]) == "trickroom": S["tr"] = 0 if S["tr"] else 5
            elif tid(m["name"]) == "tailwind": S["tw_" + side] = 4
            elif tid(m["name"]) in CHARGE_UP and t0["up_" + side] != m["name"]: own["spa"] = min(6, own.get("spa", 0) + 1)
        for k, f, m in (("me", "foe", did(a)), ("foe", "me", did(o))):    # Rock Tomb, Icy Wind, Flame Charge...: sure stat changes of a hit, unless that stat was typed
            here = S["active"] == me0 and S["foe_active"] == fa and k not in begun; d = self._foe(S) if f == "foe" else S["sets"][me0]; lost = {"me": S["me"][me0] - hx, "foe": foe0 - hy}[f] > .004
            if not m or not here or not lost or min(hx, hy) <= 0 or S["sub_" + f]: continue
            for who, (ch, q), stop in ((f, X.DROP.get(tid(m["name"]), ({}, 0)), ("Clear Body", "White Smoke", "Full Metal Body", "Shield Dust", "Mirror Armor", "Contrary")), (k, X.RAISE.get(tid(m["name"]), ({}, 0)), ())):
                if q < 1 or who == f and d.ability in stop: continue
                for st, v in ch.items():
                    if any(e.lower().replace(" ", "").startswith(("me" if who == "me" else "opp") + st) for e in ext): continue
                    S["b_" + who][st] = max(-6, min(6, S["b_" + who].get(st, 0) + v)); S["notes"].append(f"{m['name']}: {S['active'] if who == 'me' else S['foe_active']} {st} {v:+d}")
        for k, f, m in (("me", "foe", did(a)), ("foe", "me", did(o))):
            if not m or m["cat"] == "Status" or k in begun or f in into or k in into or now[f] <= 0 or now[f] >= start[f] - .004 or S["sub_" + f]: continue
            u, d = (S["sets"][me0], self._foe(S)) if k == "me" else (self._foe(S, fa), S["sets"][S["active"]]); n = S["foe_active" if f == "foe" else "active"]
            if d.ability == "Disguise":
                if f == "foe": S["ab_foe"][n] = X.BUSTED
                else: S["sets"][n] = X.busted(d)
                S["notes"].append(f"{n}'s Disguise is broken")
            for st, v in react(d, m, move_type(u, m, S["wx"])).items():
                if any(e.lower().replace(" ", "").startswith(("me" if f == "me" else "opp") + st) for e in ext): continue
                S["b_" + f][st] = max(-6, min(6, S["b_" + f].get(st, 0) + v)); S["notes"].append(f"{n}: {st} {v:+d} ({d.ability}{'' if f == 'me' or S['ab_foe'].get(n) or len(species(n)['abilities']) < 2 else ', probably'})")
            if f == "foe" and start[f] >= .99 and now[f] <= .02 and not m["multihit"] and (foe_in or t0["item"] is None):      # one hit, and 1% left
                sash = item_odds(n).get("Focus Sash", 0.) if not d.mega else 0.; st_ = stats()["pokemon"].get(species(n)["name"], {}).get("abilities", {}).get("Sturdy", 0.)
                if st_ > sash: S["ab_foe"][n] = "Sturdy"; S["notes"].append(f"{n} survived with 1%: Sturdy")
                elif sash > 0: self._item(S, "foe", n, "", f"{n} survived with 1%: its Focus Sash is used")
        first = next((("me", "foe")[e.split()[1].lower() in ("opp", "they", "foe")] for e in ext if e.lower().startswith("first ") and len(e.split()) == 2), None); ext = [e for e in ext if not e.lower().startswith("first ")]
        self._order(S, did(a), did(o), sw(a) or sw(o), first, t0, now, into, late, me0, fa)
        if "me" in into: S["me"][quit_["me"]] = left["me"]; self._enter_me(into["me"], S); me_in = True
        if "foe" in into:
            S["foe"][quit_["foe"]]["hp"] = left["foe"]; S["foe_left"] -= left["foe"] <= 0; self._enter_foe(into["foe"], S); foe_in = True
        if late: self._side_effects(S, did(a), did(o), hx, hy, me0, fa, late)
        if not foe_in and S["foe_active"] == fa: self._foe_items(S, did(a), did(o), foe0, hy, was)
        for k, n, h0, h, more in (("me", S["active"], S["me"][S["active"]], hx, sum(h > 0 for h in S["me"].values()) > 1), ("foe", S["foe_active"], S["foe"][S["foe_active"]]["hp"], hy, S["foe_left"] > 1)):
            z = S["sets"][n] if k == "me" else self._foe(S, n); evolved = S["me_mega"] == n if k == "me" else S["foe"][n]["mega"] is True
            if k not in into and more and not evolved and runs(z) and h0 > .5 >= h > 0: S["notes"].append(f"{n} fell to half HP or less, so {unevolved(z).ability} should have made it leave. If it did, undo and say who came in")
        for e in ext:
            w = e.split(); side = {"me": "me", "opp": "foe"}.get(w[0].lower())
            if tid(e) in ("oppmega", "memega", "menomega", "oppencnone"): continue
            if w[0].lower() in ("spikes", "tspikes") and len(w) == 3 and w[1] in ("me", "opp") and w[2].isdigit(): S[f"{w[0].lower()}_{'me' if w[1] == 'me' else 'foe'}"] = min(int(w[2]), 3 if w[0].lower() == "spikes" else 2); continue
            if w[0].lower() == "screens" and len(w) == 3 and w[1] in ("me", "opp"): S["scr_" + ("me" if w[1] == "me" else "foe")] = {} if w[2] == "none" else {"rf": 5, "ls": 5}; continue
            if w[0].lower() == "sub" and len(w) == 3 and w[1] in ("me", "opp"): S["sub_" + ("me" if w[1] == "me" else "foe")] = w[2] == "on"; continue
            if w[0].lower() == "wx" and len(w) == 2 and w[1].lower() in ("sun", "rain", "sand", "snow", "none"): S["wx"], S["wxt"] = (None, 0) if w[1].lower() == "none" else (w[1].capitalize(), 5); continue
            if w[0].lower() == "tr" and len(w) == 2: S["tr"] = (S["tr"] or 5) if w[1] == "on" else 0; continue
            if w[0].lower() == "tw" and len(w) == 3 and w[1] in ("me", "opp"): k = "tw_" + ("me" if w[1] == "me" else "foe"); S[k] = (S[k] or 4) if w[2] == "on" else 0; continue
            if w[0].lower() == "charge" and len(w) >= 3 and w[1] in ("me", "opp"): t = " ".join(w[2:]); S["up_" + ("me" if w[1] == "me" else "foe")] = None if t.lower() == "none" else mv(t)["name"]; continue
            if w[0].lower() == "rocks": S["rocks_" + ("me" if w[1] == "me" else "foe")] = "gone" not in w; continue
            if not side or len(w) < 2: raise ValueError(f"I don't understand '{e}'")
            if w[1].lower() == "item":
                t = " ".join(w[2:]); t = "" if tid(t) in ("none", "gone", "used") else t
                if t and tid(t) not in ITEMS: raise ValueError(f"Unknown item '{t}'")
                self._item(S, side, S["active" if side == "me" else "foe_active"], ITEMS[tid(t)]["name"] if t else "")
            elif w[1].lower() in ("brn", "par", "tox", "psn", "slp", "frz", "ywn", "ok"): S["st_" + side][S["active" if side == "me" else "foe_active"]] = {"ok": ""}.get(w[1].lower(), w[1].lower())
            else:
                import re; r = re.fullmatch(r"(atk|def|spa|spd|spe)([+-]\d)", w[1].lower())
                if not r: raise ValueError(f"I don't understand '{e}'")
                S["b_" + side][r[1]] = max(-6, min(6, S["b_" + side].get(r[1], 0) + int(r[2])))
        ours_first = first == "me" if first else V.first_chance(*tempo(S), S["tr"] > 0) > .5 if fa == S["foe_active"] and S["active"] == me0 else False
        if any(tid(t) == "haze" for t in (a, o)):                       # every stat stage is gone, except what came after it
            late_side = "foe" if tid(a) == "haze" and ours_first else "me" if tid(o) == "haze" and not ours_first else None; S["b_me"], S["b_foe"] = {}, {}
            z = did(o) if late_side == "foe" else did(a) if late_side == "me" else None
            if z and z["cat"] == "Status" and z["boosts"] and z["target"] in SELF: S["b_" + late_side] = dict(z["boosts"])
        t = S["enc_foe"]; S["enc_foe"] = (t[0], t[1] - 1) if t and t[1] > 1 and S["foe_active"] == fa and hy > 0 and not any(tid(e) == "oppencnone" for e in ext) else None
        if tid(a) == "encore" and not t and S["foe_active"] == fa and hy > 0 and not sw(o) and not S["up_foe"] and not any(tid(e) == "oppencnone" for e in ext):
            z = was if ours_first or o in ("-", "") else mv(o)["name"]
            if z and tid(z) not in ("encore", "struggle"): S["enc_foe"] = (z, 2 if ours_first else 3); S["notes"].append(f"Encore: {fa} should be locked into {z}. If it was not, add: opp enc none")
        S["me"][S["active"]], S["foe"][S["foe_active"]]["hp"] = hx, hy
        for side, n, m, h in (("me", S["active"], S["sets"][S["active"]], hx), ("foe", S["foe_active"], self._foe(S), hy)):      # Toxic Orb and Flame Orb
            z = X.ORB.get(tid(m.item or ""))
            if z and h > 0 and not S["st_" + side].get(n) and not X.immune(z, m): S["st_" + side][n] = z; S["tox_" + side] = -1; S["notes"].append(f"Assumed {n} was {STATUS_NAME[z]} by its {m.item}" + (" (Poison Heal: it will heal)" if m.ability == "Poison Heal" else ""))
        for side, n in (("me", S["active"]), ("foe", S["foe_active"])): S["tox_" + side] = S["tox_" + side] + 1 if S["st_" + side].get(n) == "tox" else 0
        S["wxt"] = max(0, S["wxt"] - 1); S["wx"] = S["wx"] if S["wxt"] else None
        for k in ("tr", "tw_me", "tw_foe"): S[k] = max(0, S[k] - 1)
        for k, n0, n in (("me", me0, S["active"]), ("foe", fa, S["foe_active"])):      # Yawn: asleep at the end of the next turn, unless it left
            if n == n0 and t0["st_" + k] == "ywn" and S["st_" + k].get(n) == "ywn" and (hx if k == "me" else hy) > 0: S["st_" + k][n] = "slp"; S["nap"].pop((k, n), None); S["notes"].append(f"{n} fell asleep (Yawn). It loses one or two turns. If it did not, choose Healthy")
            if n == n0 and k not in asleep and t0["st_" + k] not in X.ASLEEP and S["st_" + k].get(n) in X.ASLEEP: S["nap"].pop((k, n), None)
        for k, n in list(S["nap"]):
            if S["st_" + k].get(n, "") not in X.ASLEEP: S["nap"].pop((k, n))
        for k in ("scr_me", "scr_foe"): S[k] = {q: n - 1 for q, n in S[k].items() if n > 1}
        for k, n, m in (("me", me0, did(a)), ("foe", fa, did(o))):      # every move has a limited number of uses; the second half of a two-turn move is free
            if m and t0["up_" + k] != m["name"]: u = S["used_" + k].setdefault(n, {}); u[m["name"]] = u.get(m["name"], 0) + 1
        z = did(a); same = S["active"] == me0 and S["foe_active"] == fa
        S["loop"] = S["loop"] + 1 if z and z["cat"] == "Status" and z["heal"] and same and hx - hy <= pre["hx"] - pre["hy"] + .05 and hy > pre["hy"] - .03 else 0      # we healed, and nothing got better
        z2 = did(o); up = lambda m, ks: bool(m and m["cat"] == "Status" and m["boosts"] and m["target"] in SELF and any(m["boosts"].get(q, 0) > 0 for q in ks))
        S["stuck"] = 0 if not same or z and not up(z, ("atk", "spa")) else S["stuck"] + 1 if z and (up(z, ("atk",)) and up(z2, ("def",)) or up(z, ("spa",)) and up(z2, ("spd",))) else S["stuck"]      # they answered our boost with the opposite one
        if not into: self._weigh(S, pre, did(a), did(o), hx, hy, start, first, flag, me_in, foe_in, me0, fa)
        if hx <= 0: S["up_me"] = None
        if hy <= 0: S["up_foe"] = None
        S["my_entry"], S["foe_entry"] = me_in, foe_in                # just came in: Fake Out works on its next turn
        if hy <= 0: S["foe_left"] -= 1
        d1, d2 = hx <= 0, hy <= 0
        if (d1 or d2) and any(h > 0 for h in S["me"].values()) and S["foe_left"] > 0: S["need"] = (d1, d2)
    @staticmethod
    def _left(ext):
        """who left in the middle of the turn -> {side: who came in}, {side: HP it left with}, the other extras"""
        into, left, rest = {}, {}, []
        for e in ext:
            w = e.split(); k = "me"
            if w[0].lower() == "opp": k = "foe"; w = w[1:]
            elif w[0].lower() == "me" and len(w) > 1 and w[1].lower() in ("in", "out"): w = w[1:]
            if w and w[0].lower() == "in": into[k] = " ".join(w[1:])
            elif len(w) == 2 and w[0].lower() == "out":
                left[k] = float(w[1].rstrip("%")) / 100
                if not 0 <= left[k] <= 1: raise ValueError("HP must be between 0 and 100")
            else: rest.append(e)
        for k in left:
            if k not in into: raise ValueError("'out' needs who came in, for example: opp in Heatran, opp out 45")
        return into, left, rest
    @staticmethod
    def _before(S):
        a, f = S["active"], S["foe_active"]; x, y = X.retyped(S["sets"][a], S["ty_me"]), X.retyped(assumed(S, f), S["ty_foe"])
        return dict(x=x, y=y, hx=S["me"][a], hy=S["foe"][f]["hp"], bx={**S["b_me"], **screens(S, "me")}, by={**S["b_foe"], **screens(S, "foe")}, sx=S["st_me"].get(a, ""), sy=S["st_foe"].get(f, ""), wx=S["wx"], sub=(S["sub_me"], S["sub_foe"]), item=S["it_foe"].get(f), mega=S["foe"][f]["mega"], up=S["up_me"] or S["up_foe"])
    def _weigh(self, S, t, a, o, hx, hy, start, first, flag, me_in, foe_in, me0, fa):
        """what a hit says about how much damage they really take and do. Everything else that moved the HP is taken out first: healing,
        draining, berries, sand, status, a critical hit. A hit that cannot be separated from the rest says nothing; one that knocks out says 'at least'"""
        f = S["foe_active"]; wx = t["wx"]; NO = ("substitute", "painsplit", "strengthsap", "wish", "bellydrum", "curse", "endeavor", "rest", "leechseed")
        if S["wx"] != wx and S["wx"] or t["up"] or any(m and (tid(m["name"]) in X.PROTECT or m["charge"]) for m in (a, o)): return
        x = t["x"] if not me_in else S["sets"][S["active"]]; y = t["y"] if not foe_in else assumed(S, f); real_form = lambda n: not S["sets"][n].mega or S["me_mega"] == n      # our Mega Stone has not been used: other stats
        bx, by = t["bx"] if not me_in else screens(S, "me"), t["by"] if not foe_in else screens(S, "foe"); sx, sy = (S["st_me"].get(S["active"], "") if me_in else t["sx"]), (S["st_foe"].get(f, "") if foe_in else t["sy"]); H0 = {"me": start["me"], "foe": start["foe"]}; H1 = {"me": hx, "foe": hy}
        def hit(k, m, u, d, burn, z):
            """(real / expected, exact?) for the move m of side k on Pokemon d, whose own move this turn is z"""
            j = "foe" if k == "me" else "me"; h0, h1 = H0[j], H1[j]; tag = "me" if k == "me" else "opp"; that = "opp" if k == "me" else "me"; it = tid(d.item or ""); hist = None
            if not m or m["cat"] == "Status" or m["damage"] or m["multihit"] or m["name"] in ("Triple Axel", "Super Fang", "Ruination", "Nature's Madness") or f"{tag} miss" in flag or t["sub"][j == "foe"] or d.ability in ("Disguise", X.BUSTED, *X.LIBERO): return None
            if z and (tid(z["name"]) in NO or z["recoil"] or z["crash"] or z["selfdestruct"]) or it == "lifeorb" and z and z["cat"] != "Status": return None
            if m["name"] == "Knock Off" and (d.mega or S["it_foe"].get(f) == "" or j == "me"): return None
            if z and "contact" in z["flags"] and z["cat"] != "Status" and (u.ability in X.ROUGH or tid(u.item or "") == "rockyhelmet"): return None
            ours = first == k if first else None                         # did this attack come first?
            U, B = (X.retyped(u, X.type_after(u, m["name"], wx)), (bx, by) if k == "me" else (by, bx)); own, his = dict(B[0]), dict(B[1])
            if z and z["cat"] == "Status":
                if tid(z["name"]) in SCREEN and ours is not True: return None
                if z["boosts"] and z["target"] in SELF:
                    key_ = "def" if m["cat"] == "Physical" else "spd"
                    if z["boosts"].get(m["defStat"] or key_):
                        if ours is None: return None
                        if not ours:
                            for s, v in z["boosts"].items(): his[s] = max(-6, min(6, his.get(s, 0) + v))
            e = damage(U, d, m["name"], wx, max(H0[k], .01), h0, burn, boosts={**own, **{"d_" + s: v for s, v in his.items()}, **({"d_ill": 1} if (sy if j == "foe" else sx) not in ("", "ywn") else {})}) / d.stats["hp"] * (1.5 if f"{tag} crit" in flag else 1)
            if e < .06: return None
            if h1 <= 0:                                                  # it fainted: the hit did at least what was left. Only news if we expected less
                return (h0 / e, False) if h0 / e > 1.08 and not z_drains(z) and (sy if j == "foe" else sx) in ("", "ywn") and wx != "Sand" else None
            if h1 <= .02: return None
            st = sy if j == "foe" else sx; gain = -X.residual(d, "" if st == "ywn" else st, S["tox_" + j], wx)
            if st == "tox": return None
            q = heals(z, wx) if z and z["heal"] and z["cat"] == "Status" else 0.
            if q:
                if ours is None and h0 + q > 1: return None              # healed up to 100% before or after the hit: we cannot know
                if ours is False: q = min(1, h0 + q) - h0
                elif h1 >= .995: return None
            if z_drains(z): q += max(0., H0[k] - H1[k]) * u.stats["hp"] / d.stats["hp"] * z["drain"][0] / z["drain"][1]
            if f"{that} ate" in flag or it == "sitrusberry" and tid((self._foe(S, f) if j == "foe" else S["sets"][S["active"]]).item or "") != "sitrusberry": q += .25
            elif it == "sitrusberry" and h1 <= .75 and h0 - e * 1.2 <= .5: return None      # it may have eaten it
            real = h0 - h1 + q + gain; r = real / e
            return (r, True) if real >= .04 and .3 < r < 2.6 else None
        z_drains = lambda z: bool(z and z["drain"])
        r = hit("me", a, x, y, t["sx"] == "brn", o if not foe_in else None) if not me_in and real_form(me0) else None
        put = lambda k, m, r: S["hit"].setdefault(f, {}).setdefault(f"{k} " + ("phys" if m["cat"] == "Physical" else "spec"), []).append(r[0] if r[1] else ("ge", r[0]))
        same_item = foe_in or S["it_foe"].get(f) == t["item"] or tid(y.item or "") not in ("assaultvest", "choiceband", "choicespecs", "lifeorb")
        if r and same_item: put("takes", a, r)
        r = hit("foe", o, y, x, t["sy"] == "brn", a if not me_in else None) if not foe_in and real_form(S["active"]) else None
        if r and same_item: put("does", o, r)
    def _two_turns(self, S, act, old, now, me0, fa, into):
        """Dig, Fly, Phantom Force, Solar Beam...: which sides only started one this turn -> set of sides"""
        begun = set(); here = {"me": S["active"] == me0, "foe": S["foe_active"] == fa}; hp0 = {"me": S["me"][me0], "foe": S["foe"][fa]["hp"]}
        for k, f in (("me", "foe"), ("foe", "me")):
            m, was = act[k], old["up_" + k]; S["up_" + k] = None
            if not m or not m["charge"] or was == m["name"] or not here[k] or k in into: continue
            x = S["sets"][me0] if k == "me" else self._foe(S, fa); n = me0 if k == "me" else fa
            if instant(x, m, S["wx"]): continue
            if here[f] and f not in into:                               # damage in the first turn: a Power Herb. Not if their own move explains the loss
                y = S["sets"][me0] if f == "me" else self._foe(S, fa); own = act[f]; drop = hp0[f] - now[f]; e = min(hp0[f], damage(x, y, m["name"], S["wx"]) / y.stats["hp"])
                if drop > max(.13, .5 * e) and not (own and (own["crash"] or own["recoil"] or own["selfdestruct"] or tid(own["name"]) == "substitute")):
                    if not x.mega: self._item(S, k, n, "")
                    S["notes"].append(f"{m['name']} did damage at once: {n} used a Power Herb. If this was the second turn of the move, undo and type both turns"); continue
            S["up_" + k] = m["name"]; begun.add(k)
        return begun
    def _order(self, S, a, o, changed, first, old, now, into, late, me0, fa):
        """who moved first this turn, told or worked out, teaches us their Speed"""
        x, y = S["sets"][me0], self._foe(S, fa); sick = lambda k: old["st_" + k] in ("par", "slp", "frz"); hurts = lambda m: m["cat"] != "Status"; plain_ = lambda m: priority(x if m is a else y, m, 0) == 0 and tid(m["name"]) != "grassyglide"
        told = first is not None; own = lambda m: m["recoil"] or m["crash"] or m["selfdestruct"] or tid(m["name"]) in ("substitute", "bellydrum", "curse")
        chip = lambda k, m: bool(old["st_" + k]) or old["wx"] == "Sand" or tid((x if k == "me" else y).item or "") == "lifeorb"      # it may have fainted at the end of the turn
        if changed: return
        if not told and not (old["up_me"] or old["up_foe"]):
            if a and o and not into:                                    # both acted and one fainted: the one that fainted had moved before
                if now["foe"] <= 0 < now["me"] and hurts(a) and not own(o) and not chip("foe", o): first = "foe"
                elif now["me"] <= 0 < now["foe"] and hurts(o) and not own(a) and not chip("me", a): first = "me"
            elif a and not o and now["foe"] <= 0 < now["me"] and hurts(a) and not sick("foe") and not into: first = "me"
            elif o and not a and now["me"] <= 0 < now["foe"] and hurts(o) and not sick("me") and not into: first = "foe"
            elif "foe" in into and "me" not in into and a and hurts(a) and not (o and tid(o["name"]) in X.PIVOT):      # it was hit and had to leave: if it acted, it had moved before
                if runs(y) and self.gap.get("foe", 0) >= .1 and "me" not in late and not chip("foe", o) and not (o and own(o)): first = "foe" if o else None if sick("foe") else "me"
            elif "me" in into and "foe" not in into and o and hurts(o) and not (a and tid(a["name"]) in X.PIVOT):
                if runs(x) and self.gap.get("me", 0) >= .1 and "foe" not in late and not chip("me", a) and not (a and own(a)): first = "me" if a else None if sick("me") else "foe"
            elif a and o and "foe" in into and "me" not in into and hurts(a): first = "foe" if "me" in late else "me" if self.gap.get("foe", 0) >= .18 else None
            elif a and o and "me" in into and "foe" not in into and hurts(o): first = "me" if "foe" in late else "foe" if self.gap.get("me", 0) >= .18 else None
        if not first or any(m and not plain_(m) for m in (a, o)) and (not a or not o or priority(x, a, 0) != priority(y, o, 0) or "grassyglide" in (tid(a["name"]), tid(o["name"]))): return
        v = V.spe_stat((species(x.sp["from"]) if x.mega and S["me_mega"] != me0 else x.sp)["bs"]["spe"], x.spread) / x.stats["spe"] * staged_speed(x, old["wx"], old["b_me"], old["st_me"]) * (2 if old["tw_me"] else 1)
        S["spd"][fa] = S["spd"].get(fa, ()) + (V.evidence(y, old["wx"], old["b_foe"], old["st_foe"], old["tw_foe"] > 0, v, (first == "foe") != (old["tr"] > 0), old["item"]),)
        if S["it_foe"].get(fa) is None and fa not in S["nochoice"] and not y.mega:
            p = sum(q for z, q in V.posterior(y, S["spd"][fa]) if tid(z.item or "") == "choicescarf")      # a guess, not a fact: in replays a third of these calls were wrong, so it changes the Speed and nothing else
            if p >= .8: S["notes"].append(f"{fa} moved first: a Choice Scarf is likely ({100 * p:.0f}%). If the game confirms it, choose it under Item")
    def speed(self):
        """who moves first now: dict(p, lo, hi, ours, scarf, seen)"""
        S = self.S; P, mod, ours = tempo(S); L = sorted((V.speed_of(x) * mod, p) for x, p in P); c = 0.; lo = hi = L[0][0]
        for v, p in L:
            if c <= .05: lo = v
            if c < .95: hi = v
            c += p
        return dict(p=100 * V.first_chance(P, mod, ours, S["tr"] > 0), lo=int(lo), hi=int(hi), ours=int(ours), scarf=100 * sum(p for x, p in P if tid(x.item or "") == "choicescarf"), seen=len(S["spd"].get(S["foe_active"], ())), tr=S["tr"])
    def warnings(self, probs=None):
        """what the page and the terminal should point out: [text]"""
        S = self.S; out = list(S["notes"]); x, y = S["sets"][S["active"]], self._foe(S); n, f = S["active"], S["foe_active"]; F = S["foe"]
        if S["wx"]:
            t = {"Sun": "Fire moves hit 1.5x, Water moves half", "Rain": "Water moves hit 1.5x, Fire moves half", "Sand": "chip damage every turn", "Snow": "Ice types get 1.5x Defense"}[S["wx"]]; out.append(f"{S['wx']}, {S['wxt']} turn(s) left: {t}")
        for side, m, who in (("me", x, n), ("foe", y, f)):
            st = S["st_" + side].get(who, "")
            if st in X.POISON:
                if m.ability == "Poison Heal": out.append(f"{who} HEALS from poison (Poison Heal)")
                elif m.ability != "Magic Guard": out.append(f"{who} loses {100 * (1 / 8 if st == 'psn' else min(15, S['tox_' + side] + 1) / 16):.0f}% to poison at the end of this turn" + (", more every turn; switching out resets it" if st == "tox" else ""))
        if S["up_foe"]:
            t = tid(S["up_foe"]); p = self.speed()["p"]
            if t in X.AWAY: out.insert(0, f"{f} is {X.AWAY[t]} and must attack this turn: it cannot switch or choose. " + (f"We probably move first ({p:.0f}%), so our moves miss: switch to whoever takes {S['up_foe']} best" if p >= 50 else f"It probably moves first ({100 - p:.0f}%): whoever survives the hit can hit it back this turn"))
            else: out.insert(0, f"{f} is charging {S['up_foe']} and must use it this turn: it can be hit, and it cannot switch")
        elif any(tid(m) in X.AWAY for m in F[f]["rev"]): t = next(m for m in F[f]["rev"] if tid(m) in X.AWAY); out.append(f"{f} knows {t}: in the turn it disappears, moves that come after it miss")
        for z, k, h, evolved, more in ((x, n, S["me"][n], S["me_mega"] == n, sum(q > 0 for q in S["me"].values()) > 1), (self._foe(S), f, F[f]["hp"], F[f]["mega"] is True, S["foe_left"] > 1)):
            if runs(z) and not evolved and more and h > .5: out.append(f"{k} leaves when a hit takes it to half HP ({unevolved(z).ability}), unless it Mega Evolves first")
        if S["up_me"]: out.insert(0, f"{n} is in the middle of {S['up_me']}: it can only finish it")
        if S["sub_foe"]: out.append(f"{f} is behind a Substitute: status moves fail, sound moves go through")
        if y.ability == "Poison Heal" and not S["st_foe"].get(f): out.append(f"{f} may have Poison Heal: poisoning it could help it")
        z = S["my_last"]; T_ = hits(S); can = [m for m, _, hi in T_ if hi > 0]; h = F[f]["hp"]; p1 = self.speed()["p"]; first_ = lambda m: priority(x, MOVES[tid(m)], S["me"][n]) > 0 or p1 >= 95
        may = X.choice(x) and z; sure = [m for m, lo, _ in T_ if lo >= h and MOVES[tid(m)]["acc"] >= 100 and tid(m) not in ("suckerpunch", "thunderclap", "firstimpression", "fakeout") and (not may or m == z)]
        if h >= .99 and not y.mega and (tid(y.item or "") == "focussash" or item_odds(y.name).get("Focus Sash", 0.) > .1 and S["it_foe"].get(f) is None or stats()["pokemon"].get(y.name, {}).get("abilities", {}).get("Sturdy", 0.) > .1): sure = []
        if sure: q = [m for m in sure if first_(m)]; out.append(f"Sure KO if {f} stays in: " + (f"{', '.join(q)} (moves first)" if q else f"{', '.join(sure)}, if we get to move"))
        if X.choice(x) and z: out.insert(0, f"{n} is locked into {z} ({x.item})" + ("" if z in can or MOVES[tid(z)]["cat"] == "Status" else f", and it does 0 damage to {f}: only a switch helps"))
        touch = [m for m in x.moves if "contact" in MOVES[tid(m)]["flags"]]; cost = X.ROUGH.get(y.ability, 0) + (1 / 6 if tid(y.item or "") == "rockyhelmet" else 0)
        why = " + ".join(t for t in (y.ability if y.ability in X.ROUGH else "", ("" if f in S["it_foe"] else "probable ") + "Rocky Helmet" if tid(y.item or "") == "rockyhelmet" else "") if t)
        if touch and cost and x.ability != "Magic Guard": out.append(f"{why}: each contact hit costs us {100 * cost:.0f}% ({', '.join(touch)})")
        elif touch and y.ability in X.CONTACT: out.append(f"{y.ability}: contact hits have a 30% chance to leave us {STATUS_NAME[X.CONTACT[y.ability]]}")
        if tid(y.item or "") == "leftovers" and f in S["it_foe"] and not any("holds Leftovers" in t for t in out): out.append(f"{f} has Leftovers: +6% every turn, also while it uses Protect")
        gone = [m for m in F[f]["rev"] if tid(m) in X.PIVOT]
        if gone and S["foe_left"] > 1: out.append(f"{f} can leave with {', '.join(gone)}: if it is faster, our move hits the one that comes in")
        shown = {tid(m) for q in F.values() for m in q["rev"]}; plan = shown & STALL
        if S["tspikes_me"] or "toxic" in shown or len(plan) >= 2:
            safe = [k for k, h in S["me"].items() if h > 0 and (X.immune("psn", S["sets"][k]) or not shown & {"toxic"} and not X.grounded(S["sets"][k]))]
            out.append("STALL PLAN" + (f" ({', '.join(sorted(MOVES[m]['name'] for m in plan))})" if plan else "") + (f". Toxic Spikes on our side: {S['tspikes_me']} layer(s)" if S["tspikes_me"] else "") + ". Long fights favour them: attack early. " + (f"Safe from their poison: {', '.join(safe)}" if safe else "None of ours is safe from poison"))
        elif species(f)["name"] == "Glimmora" and y.ability == "Toxic Debris": out.append("Physical hits on Glimmora lay Toxic Spikes on our side (Toxic Debris)")
        p = sum(v for (k, w), v in (probs or {}).items() if k != "attack")
        if p >= .4 and any(tid(m) in ("suckerpunch", "thunderclap") for m in x.moves): out.append(f"Sucker Punch fails if they do not attack: {100 * p:.0f}% likely")
        return out
    def advice(self):
        S = self.S; bring = {}; res, pr, cats = decide(S, self.md, bring); out = []
        name = lambda k, w: f"switch to {w}" if k == "switch" else w + (f", then bring {bring[w]}" if w in bring else "")
        v, k, w = res[0]; m = S["sets"][S["active"]]
        out.append(f">> PLAY: {name(k, w)}" + ("  (Mega Evolve)" if m.mega and k == "move" and S["me_mega"] is None else ""))
        if len(res) > 1: out.append(f"   next best: " + ", ".join(f"{name(k2, w2)} ({v2 - v:+.2f})" for v2, k2, w2 in res[1:3]) + ("   <- very close call" if v - res[1][0] < .05 else ""))
        z = self.speed(); out.append(f"   speed: we move first {z['p']:.0f}% (ours {z['ours']}, theirs {z['lo']}-{z['hi']}, " + (f"learned from {z['seen']} turn(s))" if z["seen"] else "estimate)"))
        out.append("   they will: " + ", ".join(f"{name(a, b)} {100 * p:.0f}%" for (a, b), p in list(pr.items())[:4])); out.append("   our damage: " + ", ".join(f"{m} {100 * lo:.0f}-{100 * hi:.0f}%" for m, lo, hi in hits(S))); out += [f"   ! {t}" for t in self.warnings(pr)]; return "\n".join(out)
    def show(self):
        S = self.S; f = lambda b: " ".join(f"{k}{v:+d}" for k, v in b.items() if v)
        print("   ours:   " + ", ".join(f"{'*' if n == S['active'] else ''}{n} {100 * h:.0f}% {S['st_me'].get(n, '')}".strip() for n, h in S["me"].items()) + "  " + f(S["b_me"]))
        print("   theirs: " + ", ".join(f"{'*' if n == S['foe_active'] else ''}{n} {100 * x['hp']:.0f}% {S['st_foe'].get(n, '')}".strip() for n, x in S["foe"].items()) + "  " + f(S["b_foe"]) + f"  ({S['foe_left']} left)")
    def finish(self, result):
        """update every module: battle model, meta we face, member results"""
        from .updater import record
        self.run()
        with (DATA / "observations.jsonl").open("a", encoding="utf-8") as h:
            for o in self.obs: h.write(json.dumps(o) + "\n")
        L = {k: dict(v) for k, v in (B.LEARNED or {}).items()}             # moves never seen before become possible
        for n, x in self.S["foe"].items():
            form = foe_form(n, x["mega"]); prof = B.profile(form)[1]
            for m in x["rev"]:
                if prof.get(m, 0) < .15: L.setdefault(species(form)["name"], {})[m] = max(.15, L.get(species(form)["name"], {}).get(m, 0))
        B.set_learned(L); B.save(self.md)
        record(self.d["opp"], self.d["picks"], result, list(self.S["foe"]), note=f"live {self.d['start']}", score=self.d.get("score"))
        (DATA / "matches").mkdir(exist_ok=True); (DATA / "matches" / f"{self.d['start']}.json").write_text(json.dumps({**self.d, "result": result}), encoding="utf-8"); self.f.unlink(missing_ok=True)
        return len(self.obs)

def effects():
    """what our own results say about each member, on the scale of the pick game"""
    from .updater import matches, fit
    ms = matches()
    if len(ms) < 5: return None
    ix, b, _ = fit(ms); s = max(b[1], .5)
    return {"w": {k[1]: b[i] / s for k, i in ix.items() if k[0] == "w"}, "u": {k[1]: b[i] / s for k, i in ix.items() if k[0] == "u"}}

def play(opp=None, resume=False, say=None, ask=input):
    f = DATA / "live.json"
    if say is not None or resume or (f.exists() and not opp):
        if not f.exists(): raise SystemExit("No match in progress. Start with: python -m champs play --opp \"their six\"")
        s = Session(); s.run()
    else:
        if not opp: opp = [x.strip() for x in ask("Their six Pokemon (comma separated): ").split(",") if x.strip()]
        if len(opp) != 6: raise SystemExit("I need all six Pokemon from team preview.")
        s = Session(opp); best = choose_three(s.team, s.d["opp"], effects())
        print("\n>> BRING (lead first): " + ", ".join(best[0][1])); [print(f"   alternative: {', '.join(t)}") for p, t in best[1:] if p > .1]
        t = ask("Enter to accept, or type your three (lead first): ").strip(); picks = [s.ours(x) for x in t.split(",")] if t else best[0][1]
        if len(set(picks)) != 3: raise SystemExit("Pick exactly three.")
        s.d["picks"] = picks; s.save()
    def step(ln):
        c = ln.strip(); l = c.lower()
        if not c: return True
        if l == "help": print(HELP); return True
        if l == "quit": print("Match kept. Continue with: python -m champs play"); return False
        if l == "undo": s.undo(); return True
        if l == "state": s.S and s.show(); return True
        if l in ("win", "loss"):
            if not s.S: raise ValueError("The match has not started")
            n = s.finish(l); print(f"Saved. Learned from {n} opponent decisions, the Pokemon you faced and the result.\nRun `python -m champs review` to see if the team should change."); return False
        s.say(c); return True
    def prompt():
        S = s.S
        if S is None: return f"Their lead? (ours is {s.d['picks'][0]}): "
        if not any(h > 0 for h in S["me"].values()) or S["foe_left"] <= 0: print("Match over."); return "win or loss? "
        if S["need"]:
            if S["need"][0]: print(">> SEND IN: " + ", ".join(f"{n} ({v:+.2f})" for v, n in send_in(S)))
            return {(1, 0): "Who do we send in? ", (0, 1): "Who do they send in? ", (1, 1): "Ours / theirs coming in? "}[tuple(map(int, S["need"]))]
        print(); s.show(); print(s.advice()); return "What happened? "
    def translate(c):
        S = s.S
        if c.strip().lower().split(" ")[0] in ("help", "quit", "undo", "state", "win", "loss", ""): return c
        if S is None: return f"start / {s.d['picks'][0]} / {c}"
        if S["need"]: return {(1, 0): f"in / {c} / -", (0, 1): f"in / - / {c}", (1, 1): "in / " + (c if "/" in c else c.replace(",", " / ", 1))}[tuple(map(int, S["need"]))]
        return c
    if say is not None:
        try: go = step(translate(say))
        except ValueError as e: print(f"!! {e}"); return
        if go: print("(" + prompt().strip() + ")")
        return
    print("Type `help` for the format.")
    while True:
        try:
            if not step(translate(ask(prompt()))): return
        except ValueError as e: print(f"!! {e}")
        except (EOFError, KeyboardInterrupt): print("\nMatch kept. Continue with: python -m champs play"); return
