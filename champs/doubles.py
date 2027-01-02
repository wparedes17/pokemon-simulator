"""Doubles engine: a compact 2v2 turn resolver, position evaluation, a fast playout policy and one-turn search.

Covers what decides Doubles: spread damage, Protect, Fake Out, redirection, Tailwind, Trick Room, speed order, weather,
terrain, Intimidate, Helping Hand, screens, Wide/Quick Guard, pivots. Anything else is ignored rather than guessed.
Side 0 is ours, side 1 theirs. An action is ("move", name, target) with target 0/1 = foe slot, 2 = ally, None = no choice,
or ("switch", pokemon name, None).
"""
import random
from functools import lru_cache
from itertools import product
from .dex import MOVES, ITEMS, tid, species
from .engine import Mon, damage, WEATHER, speed as base_speed, priority

TERRAIN = {"Grassy Surge": "Grassy", "Psychic Surge": "Psychic", "Electric Surge": "Electric", "Misty Surge": "Misty"}
SEEDS = {"grassyseed": ("Grassy", "def"), "psychicseed": ("Psychic", "spd"), "electricseed": ("Electric", "def"), "mistyseed": ("Misty", "spd")}
PROTECT = {"protect", "detect", "spikyshield", "banefulbunker", "kingsshield", "silktrap", "burningbulwark", "obstruct"}
REDIRECT = {"followme", "ragepowder"}
FIRST = {"fakeout", "firstimpression"}
NEVER = {"counter", "mirrorcoat", "metalburst", "comeuppance", "bide", "dreameater", "belch", "lastresort", "focuspunch", "spitup", "finalgambit"}
SPREAD = {"allAdjacentFoes", "allAdjacent"}
NO_INTIM = {"Clear Body", "White Smoke", "Hyper Cutter", "Inner Focus", "Oblivious", "Own Tempo", "Scrappy", "Mirror Armor", "Full Metal Body"}
STATUS = {"willowisp": "brn", "thunderwave": "par", "nuzzle": "par", "toxic": "tox", "spore": "slp", "sleeppowder": "slp", "hypnosis": "slp", "yawn": "slp",
          "glare": "par", "stunspore": "par", "poisonpowder": "tox", "darkvoid": "slp", "lovelykiss": "slp", "sing": "slp"}
WX = {"sunnyday": "Sun", "raindance": "Rain", "sandstorm": "Sand", "snowscape": "Snow", "chillyreception": "Snow"}
HP_ATT = {"eruption", "waterspout", "dragonenergy", "reversal", "flail"}

class U:
    __slots__ = ("mon", "hp", "b", "st", "used", "entered", "prot", "last", "lock", "taunt", "evo", "full", "perish")
    def __init__(s, mon, hp=1.):
        s.mon, s.hp, s.b, s.st, s.used, s.entered, s.prot, s.last, s.lock, s.taunt, s.evo, s.full, s.perish = mon, hp, {}, "", False, True, False, None, 0, 0, False, None, 0
    def copy(s):
        n = U.__new__(U)
        for k in U.__slots__: setattr(n, k, getattr(s, k))
        n.b = dict(s.b); return n
    @property
    def name(s): return s.mon.name

class State:
    __slots__ = ("act", "bench", "tw", "scr", "wx", "wxt", "ter", "tert", "tr", "hidden", "slack", "busy")
    def __init__(s):
        s.act, s.bench, s.tw, s.scr = [[None, None], [None, None]], [[], []], [0, 0], [{}, {}]
        s.wx, s.wxt, s.ter, s.tert, s.tr, s.hidden = None, 0, None, 0, 0, [0, 0]       # hidden: picked but not seen yet
        s.slack, s.busy = 1., False                                             # slack: factor on the Speed we assume for them; busy: a turn is being played
    def copy(s):
        n = State.__new__(State); n.act = [[u and u.copy() for u in x] for x in s.act]; n.bench = [[u.copy() for u in x] for x in s.bench]
        n.tw, n.scr = list(s.tw), [dict(x) for x in s.scr]; n.wx, n.wxt, n.ter, n.tert, n.tr, n.hidden = s.wx, s.wxt, s.ter, s.tert, s.tr, list(s.hidden); n.slack, n.busy = s.slack, s.busy; return n
    def left(s, i): return sum(1 for u in s.act[i] if u and u.hp > 0) + sum(1 for u in s.bench[i] if u.hp > 0) + s.hidden[i]

@lru_cache(maxsize=None)
def _strip(m): return Mon(m.name, "", m.ability, m.moves, m.spread, m.usage)
def spend(u): u.used = True; u.mon = _strip(u.mon)

@lru_cache(maxsize=None)
def grounded(m): return not ("Flying" in m.sp["types"] or m.ability in ("Levitate", "Eelevate") or tid(m.item or "") == "airballoon")

@lru_cache(maxsize=2000000)
def _dmg(a, d, mv, wx, ha, hd, brn, ab, db):
    return damage(a, d, mv, wx, ha, hd, brn, .925, {**dict(ab), **{"d_" + k: v for k, v in db}}) / d.stats["hp"]

_t = lambda b: tuple(sorted((k, v) for k, v in b.items() if v and k != "spe"))
_KO = lambda s: tid(s.item or "")

def hit(S, a, sa, d, mv, spread=False, hh=False):
    """expected fraction of d's max HP (accuracy not included)"""
    m = MOVES[mv]; ha = round(max(a.hp, .05), 1) if mv in HP_ATT or a.hp <= .34 else 1.
    x = _dmg(a.mon, d.mon, mv, S.wx, ha, 1. if d.hp >= .999 else .9, a.st == "brn", _t(a.b), _t(d.b))
    if not x: return 0.
    if mv == "lastrespects": x *= 1 + max(0, min(3, 4 - S.left(sa)))
    if spread: x *= .75
    if hh: x *= 1.5
    ty = m["type"]
    if S.ter:
        if grounded(a.mon) and {"Grassy": "Grass", "Psychic": "Psychic", "Electric": "Electric"}.get(S.ter) == ty: x *= 1.3
        if mv == "expandingforce" and S.ter == "Psychic" and grounded(a.mon): x *= 1.5
        if mv == "risingvoltage" and S.ter == "Electric" and grounded(d.mon): x *= 2
        if S.ter == "Misty" and ty == "Dragon" and grounded(d.mon): x *= .5
        if S.ter == "Grassy" and mv in ("earthquake", "bulldoze", "magnitude") and grounded(d.mon): x *= .5
    sc = S.scr[1 - sa]
    if sc and not m["willCrit"] and a.mon.ability != "Infiltrator" and (sc.get("veil") or sc.get("ref" if m["cat"] == "Physical" else "ls")): x *= 2 / 3
    return x

def is_spread(S, u, m):
    return m["target"] in SPREAD or (m["name"] == "Expanding Force" and S.ter == "Psychic" and grounded(u.mon))

def spd(S, u, side):
    v = base_speed(u.mon, S.wx); k = u.b.get("spe", 0); v *= (2 + k) / 2 if k >= 0 else 2 / (2 - k)
    if S.tw[side]: v *= 2
    if side: v *= S.slack
    if u.st == "par": v *= .5
    if u.used and u.mon.ability == "Unburden": v *= 2
    if S.ter == "Electric" and u.mon.ability == "Surge Surfer": v *= 2
    return -v if S.tr else v

def prio(S, u, m):
    p = priority(u.mon, m, u.hp)
    if m["name"] == "Grassy Glide" and S.ter == "Grassy" and grounded(u.mon): p += 1
    return p

@lru_cache(maxsize=None)
def base_ability(m):
    """ability before Mega Evolving: Salamence still brings Intimidate, Dragonite still has Inner Focus"""
    ab = species(m.sp["from"])["abilities"]; return next((a for a in ab if a == "Intimidate" or a in WEATHER), ab[0])
@lru_cache(maxsize=None)
def plain_form(m): return Mon(m.sp["from"], m.item, base_ability(m), m.moves, m.spread, m.usage)
def ability(u): return base_ability(u.mon) if u.mon.mega and not u.evo else u.mon.ability
def settle(u):
    """during a turn a Pokemon that has not Mega Evolved has its normal stats and ability; `full` remembers what it can become"""
    if u and u.mon.mega and not u.evo: u.full, u.mon = u.mon, plain_form(u.mon)

def boost(u, d, foe=False):
    if foe and ability(u) in ("Clear Body", "White Smoke", "Full Metal Body") : d = {k: v for k, v in d.items() if v > 0}
    if ability(u) == "Contrary": d = {k: -v for k, v in d.items()}
    drop = any(v < 0 for v in d.values())
    for k, v in d.items():
        if k in ("atk", "def", "spa", "spd", "spe"): u.b[k] = max(-6, min(6, u.b.get(k, 0) + v))
    if drop and foe:
        if ability(u) == "Defiant": u.b["atk"] = min(6, u.b.get("atk", 0) + 2)
        if ability(u) == "Competitive": u.b["spa"] = min(6, u.b.get("spa", 0) + 2)
    if drop and tid(u.mon.item or "") == "whiteherb":
        for k in list(u.b):
            if u.b[k] < 0: u.b[k] = 0
        spend(u)

def set_terrain(S, t):
    S.ter, S.tert = t, 5
    for s in S.act:
        for u in s:
            if u and u.hp > 0: _seed(S, u)
def _seed(S, u):
    q = SEEDS.get(tid(u.mon.item or ""))
    if q and q[0] == S.ter: u.b[q[1]] = min(6, u.b.get(q[1], 0) + 1); spend(u)

def enter(S, side, slot, u):
    """switch-in effects"""
    S.act[side][slot] = u; u.entered, u.prot, u.last, u.b, u.lock, u.taunt, u.perish = True, False, None, {}, 0, 0, 0; _seed(S, u); on_field(S, side, slot, u, ability(u))
    if S.busy: settle(u)

def on_field(S, side, slot, u, a):
    """abilities that trigger on entry or on Mega Evolution"""
    if a in WEATHER: S.wx, S.wxt = WEATHER[a], 5
    if a in TERRAIN: set_terrain(S, TERRAIN[a])
    if a == "Intimidate":
        for f in S.act[1 - side]:
            if f and f.hp > 0:
                if ability(f) in NO_INTIM: continue
                if ability(f) == "Guard Dog": boost(f, {"atk": 1})
                else: boost(f, {"atk": -1}, True)
    if a == "Hospitality":
        al = S.act[side][1 - slot]
        if al and al.hp > 0: al.hp = min(1, al.hp + .25)

def alive(S, side): return [i for i in (0, 1) if S.act[side][i] and S.act[side][i].hp > 0]

def best_in(S, side):
    """index on the bench of the most useful replacement"""
    foes = [S.act[1 - side][i] for i in alive(S, 1 - side)]; best = (-9, None)
    for i, u in enumerate(S.bench[side]):
        if u.hp <= 0: continue
        v = sum(min(1, threat(S, u, side, f)) - min(1, threat(S, f, 1 - side, u) / max(u.hp, .05)) for f in foes) + .2 * u.hp
        if v > best[0]: best = (v, i)
    return best[1]

def _pivot(S, side, slot):
    i = best_in(S, side)
    if i is None: return
    u = S.act[side][slot]; n = S.bench[side].pop(i); S.bench[side].append(u); u.b, u.perish = {}, 0; enter(S, side, slot, n)

def resolve(S, A, rng=None, book=False, hold=()):
    """play one turn. A[side][slot] = action or None. Without rng: expected values (a move of 70%+ accuracy hits, and the risk
    is charged to the returned penalty). book=True only keeps the books (boosts, field, statuses) for a turn that really happened.
    hold: slots (side, slot) that did not Mega Evolve although they could."""
    S = S.copy(); pen = 0.; who = {}; S.busy = True
    for x in S.act:
        for u in x: settle(u)
    for sd in (0, 1):
        for sl in (0, 1):
            u, a = S.act[sd][sl], A[sd][sl]
            if u and u.hp > 0 and a: who[(sd, sl)] = (u, a)
    fresh = {k: u.entered for k, (u, _) in who.items()}
    for (sd, sl), (u, a) in sorted(who.items(), key=lambda q: -spd(S, q[1][0], q[0][0])):
        if a[0] == "switch":
            i = next((i for i, n in enumerate(S.bench[sd]) if n.name == a[1] and n.hp > 0), None)
            if i is not None: n = S.bench[sd].pop(i); S.bench[sd].append(u); u.b, u.perish = {}, 0; enter(S, sd, sl, n)
    for (sd, sl), (u, a) in who.items():
        if a[0] == "move" and u.full and (sd, sl) not in hold:
            u.mon, u.full, u.evo = u.full, None, True
            if u.mon.ability != base_ability(u.mon): on_field(S, sd, sl, u, u.mon.ability)
    todo = {k: v for k, v in who.items() if v[1][0] == "move"}; prot, redir, hh, flinch = set(), {}, set(), set(); wide, quick = set(), set(); moved = set()
    protected_now = set()
    while todo:
        k = max(todo, key=lambda q: (prio(S, todo[q][0], MOVES[tid(todo[q][1][1])]), spd(S, todo[q][0], q[0]), q[0])); u, (_, name, tgt) = todo.pop(k); sd, sl = k; moved.add(k)
        if u.hp <= 0 or S.act[sd][sl] is not u or (not book and (k in flinch or u.st == "slp")): continue
        mv = tid(name); m = MOVES[mv]; fo = 1 - sd; p = prio(S, u, m); al = S.act[sd][1 - sl]; acc = m["acc"] / 100
        if u.mon.ability == "No Guard": acc = 1.
        if u.taunt and m["cat"] == "Status": continue
        u.last = name
        if mv in ("electroshot", "meteorbeam"): boost(u, {"spa": 1})
        if mv in PROTECT:
            if u.prot and not book:
                if rng is None or rng.random() > 1 / 3: continue
            prot.add(k); protected_now.add(k); continue
        if m["cat"] == "Status":
            if mv in REDIRECT: redir[sd] = (sl, mv); continue
            if mv == "helpinghand": hh.add((sd, 1 - sl)); continue
            if mv == "wideguard": wide.add(sd); continue
            if mv == "quickguard": quick.add(sd); continue
            if mv == "tailwind": S.tw[sd] = S.tw[sd] or 4; continue      # it fails while it is still blowing
            if mv == "trickroom": S.tr = 0 if S.tr else 5; continue
            if mv in WX: S.wx, S.wxt = WX[mv], 5
            if mv in ("reflect", "lightscreen"): S.scr[sd].setdefault("ref" if mv == "reflect" else "ls", 5); continue
            if mv == "auroraveil":
                if S.wx == "Snow": S.scr[sd].setdefault("veil", 5)
                continue
            if mv == "perishsong":
                for x in S.act:
                    for q in x:
                        if q and q.hp > 0 and not q.perish and q.mon.ability != "Soundproof": q.perish = 4      # it faints at the end of the third turn after this one
                continue
            if mv.endswith("terrain") and mv[:-7].capitalize() in ("Grassy", "Psychic", "Electric", "Misty"): set_terrain(S, mv[:-7].capitalize()); continue
        t = m["target"]
        if t in ("self", "allySide", "allyTeam", "allies", "adjacentAllyOrSelf", "adjacentAlly"):
            us = [al] if t == "adjacentAlly" else [u, al] if t in ("allies", "allySide", "allyTeam") else [al if tgt == 2 and t == "adjacentAllyOrSelf" else u]
            for x in us:
                if x and x.hp > 0:
                    if m["boosts"]: boost(x, m["boosts"])
                    if m["heal"]: x.hp = min(1, x.hp + m["heal"][0] / m["heal"][1])
            if m["selfSwitch"] and not book: _pivot(S, sd, sl)
            continue
        spread = is_spread(S, u, m); live = alive(S, fo); ts = []
        if spread:
            ts = [(fo, i) for i in live]
            if t == "allAdjacent" and al and al.hp > 0: ts.append((sd, 1 - sl))
        elif t in ("all", "foeSide"): ts = [(fo, i) for i in live] if m["boosts"] else []
        elif tgt == 2: ts = [(sd, 1 - sl)] if al and al.hp > 0 else []
        elif live:
            i = tgt if tgt in live else live[0]
            if fo in redir and redir[fo][0] in live and not (redir[fo][1] == "ragepowder" and ("Grass" in u.mon.sp["types"] or u.mon.ability == "Overcoat")) and u.mon.ability not in ("Stalwart", "Propeller Tail"): i = redir[fo][0]
            ts = [(fo, i)]
        multi = len(ts) > 1; done = 0.; alive_before = [S.act[x][y] for x, y in ts]
        for (tsd, tsl), d in zip(ts, alive_before):
            if d is None or d.hp <= 0: continue
            foe = tsd != sd
            if (tsd, tsl) in prot and not (mv in ("feint",) or (u.mon.ability == "Unseen Fist" and "contact" in m["flags"])): continue
            if foe and spread and tsd in wide or foe and p > 0 and tsd in quick: continue
            if foe and p > 0 and ((S.ter == "Psychic" and grounded(d.mon)) or any(x and x.hp > 0 and x.mon.ability in ("Armor Tail", "Queenly Majesty", "Dazzling") for x in S.act[tsd])): continue
            if m["cat"] == "Status":
                if foe and (d.mon.ability in ("Good as Gold", "Magic Bounce") or (u.mon.ability == "Prankster" and "Dark" in d.mon.sp["types"]) or ("powder" in m["flags"] and "Grass" in d.mon.sp["types"])): continue
                if rng and rng.random() > acc: continue
                if m["boosts"]: boost(d, m["boosts"], foe)
                if mv in STATUS and not d.st and _can(STATUS[mv], m, d) and not (S.ter and grounded(d.mon) and (S.ter == "Misty" or (S.ter == "Electric" and STATUS[mv] == "slp"))): d.st = STATUS[mv]; pen += 0 if rng else (1 - acc) * .4 * (1 if sd == 0 else -1)
                if mv == "taunt": d.taunt = 3
                if mv == "encore" and d.last: d.lock = 3
                if m["heal"]: d.hp = min(1, d.hp + m["heal"][0] / m["heal"][1])
                continue
            if mv in NEVER or (mv in FIRST and not fresh[k]): continue
            if mv in ("suckerpunch", "thunderclap") and ((tsd, tsl) in moved or (tsd, tsl) not in who or who[(tsd, tsl)][1][0] == "switch" or MOVES[tid(who[(tsd, tsl)][1][1])]["cat"] == "Status"): continue
            x = hit(S, u, sd, d, mv, multi, k in hh)
            if not x: continue
            if book: x = 1e-9
            if m["charge"] and not (S.wx == "Sun" and "Solar" in m["name"]) and not (S.wx == "Rain" and mv == "electroshot") and tid(u.mon.item or "") != "powerherb": x *= .5
            if m["recharge"]: x *= .7
            if rng:
                if rng.random() > acc: continue
                x *= rng.uniform(.92, 1.08) * (1.5 if rng.random() < .042 else 1)
            elif acc < .7: x *= acc
            elif acc < 1: pen += (1 - acc) * min(x, d.hp) * (1 if foe else -1) * (1 if sd == 0 else -1)
            if d.mon.ability == "Disguise" and d.hp >= .999: x = .125
            it = tid(d.mon.item or "")
            if x >= d.hp >= .999 and (it == "focussash" or d.mon.ability == "Sturdy") and not m["multihit"]:
                x = d.hp - .01
                if it == "focussash": spend(d)
            elif ITEMS.get(it, {}).get("resist") == m["type"] and x < d.hp: spend(d)
            x = min(x, d.hp); d.hp -= x; done += x * d.mon.stats["hp"] / u.mon.stats["hp"]
            if d.hp <= .001 and not book: d.hp = 0.
            elif d.hp <= .5 and it == "sitrusberry": d.hp += .25; spend(d)
            if "contact" in m["flags"] and u.mon.ability != "Magic Guard": u.hp -= (1 / 8 if d.mon.ability in ("Rough Skin", "Iron Barbs") else 0) + (1 / 6 if it == "rockyhelmet" else 0)
            if mv == "fakeout" and d.mon.ability != "Inner Focus" and it != "covertcloak": flinch.add((tsd, tsl))
            if mv == "knockoff" and d.mon.item and not d.mon.mega and not d.full: spend(d)
            if mv in ("icywind", "electroweb", "bulldoze", "rocktomb", "lowsweep", "mudshot") and d.hp > 0: boost(d, {"spe": -1}, foe)
            if mv in ("snarl", "strugglebug") and d.hp > 0: boost(d, {"spa": -1}, foe)
            if mv == "nuzzle" and not d.st and _can("par", m, d): d.st = "par"
            if d.mon.ability == "Stamina" and d.hp > 0: boost(d, {"def": 1})
            if d.mon.ability == "Weak Armor" and m["cat"] == "Physical": boost(d, {"def": -1, "spe": 2})
        if done:
            if m["drain"]: u.hp = min(1, u.hp + done * m["drain"][0] / m["drain"][1])
            if m["recoil"] and u.mon.ability not in ("Rock Head", "Magic Guard"): u.hp -= done * m["recoil"][0] / m["recoil"][1]
            if tid(u.mon.item or "") == "lifeorb" and u.mon.ability not in ("Magic Guard", "Sheer Force"): u.hp -= .1
            if m["selfBoost"]: boost(u, m["selfBoost"])
        if m["selfdestruct"]: u.hp = 0
        if u.hp <= .001: u.hp = 0.
        if u.hp > 0 and not book and m["selfSwitch"] and (done or m["cat"] == "Status"): _pivot(S, sd, sl)
    for sd in (0, 1):
        for sl in (0, 1):
            u = S.act[sd][sl]
            if not u or u.hp <= 0: continue
            if (sd, sl) in who and who[(sd, sl)][0] is u: u.entered = False
            u.prot = (sd, sl) in protected_now; u.lock = max(0, u.lock - 1); u.taunt = max(0, u.taunt - 1); a = u.mon.ability
            if u.perish:
                u.perish -= 1
                if not u.perish and not book: u.hp = 0.; continue
            if a == "Magic Guard": continue
            if tid(u.mon.item or "") == "leftovers": u.hp += 1 / 16
            if S.ter == "Grassy" and grounded(u.mon): u.hp += 1 / 16
            if S.wx == "Sand" and not set(u.mon.sp["types"]) & {"Rock", "Ground", "Steel"} and a not in ("Overcoat", "Sand Rush", "Sand Force", "Sand Veil"): u.hp -= 1 / 16
            if u.st == "brn": u.hp -= 1 / 16
            if u.st == "tox": u.hp -= 1 / 8
            if rng and u.st == "slp" and rng.random() < .4: u.st = ""
            u.hp = min(1, u.hp) if u.hp > .001 else 0.
    S.tw = [max(0, x - 1) for x in S.tw]; S.tr = max(0, S.tr - 1); S.wxt = max(0, S.wxt - 1); S.tert = max(0, S.tert - 1); S.scr = [{k: v - 1 for k, v in x.items() if v > 1} for x in S.scr]
    if not S.wxt: S.wx = None
    if not S.tert: S.ter = None
    for u in [u for x in S.act + S.bench for u in x if u and u.full]: u.mon, u.full = u.full, None
    S.busy = False
    return S, pen

def _can(st, m, d):
    t = d.mon.sp["types"]
    return not (st == "brn" and "Fire" in t or st == "par" and ("Electric" in t or (m["type"] == "Electric" and "Ground" in t)) or st == "tox" and set(t) & {"Poison", "Steel"} or d.mon.ability == "Purifying Salt")

@lru_cache(maxsize=None)
def attacks(m): return tuple(tid(x) for x in m.moves if MOVES[tid(x)]["cat"] != "Status" and tid(x) not in FIRST and tid(x) not in NEVER)

def threat(S, a, sa, d):
    """best single hit next turn, accuracy included"""
    ms = attacks(a.mon)
    if tid(a.mon.item or "").startswith("choice") and a.last and tid(a.last) in ms: ms = (tid(a.last),)
    return max((hit(S, a, sa, d, mv, is_spread(S, a, MOVES[mv])) * MOVES[mv]["acc"] / 100 * (.5 if MOVES[mv]["recharge"] else 1) for mv in ms), default=0.)

W = dict(ko=.5, pos=.45, slow=.55, sup=.05, tw=.05, hold=.03, slack=.12, deep=.5, top2=5, rep2=5)
PERISH = {1: .35, 2: .7, 3: .9}            # part of a Pokemon's worth left with this many turns to live: it can still leave, for a price
def evaluate(S):
    """+ is good for side 0"""
    n0, n1 = S.left(0), S.left(1)
    if not n0 or not n1: return 0. if n0 == n1 else (6. if n0 else -6.)
    v = 0.; mat = lambda h: 0. if h <= 0 else W["ko"] + (1 - W["ko"]) * h
    for sd, sg in ((0, 1), (1, -1)):
        v += sg * (sum(mat(u.hp) * ((.05 if u.perish == 1 else .5) if u.perish < 3 and trapped(S, sd, u) else PERISH[u.perish]) if u.perish else mat(u.hp) - (.25 if u.st == "slp" else .1 if u.st in ("brn", "par", "tox") else 0) for u in S.act[sd] + S.bench[sd] if u and u.hp > 0) + S.hidden[sd])
        for i in alive(S, sd):
            u = S.act[sd][i]
            if u.st == "slp": continue
            q = 0.
            for j in alive(S, 1 - sd):
                f = S.act[1 - sd][j]; x = min(1., threat(S, u, sd, f) / max(f.hp, .02)); q = max(q, x * (1 if spd(S, u, sd) > spd(S, f, 1 - sd) else W["slow"]) * mat(f.hp))
            v += sg * W["pos"] * q
        v += sg * W["tw"] * max(0, S.tw[sd] - 1)
    return v

# ---------------------------------------------------------------- actions
def trapped(S, sd, u):
    """Shadow Tag and the like: it cannot switch out"""
    t = u.mon.sp["types"]
    if "Ghost" in t or tid(u.mon.item or "") == "shedshell": return False
    return any(ability(f) == "Shadow Tag" and ability(u) != "Shadow Tag" or ability(f) == "Arena Trap" and grounded(u.mon) or ability(f) == "Magnet Pull" and "Steel" in t for f in S.act[1 - sd] if f and f.hp > 0)

def legal(S, sd, sl, switches=True):
    u = S.act[sd][sl]
    if not u or u.hp <= 0: return [None]
    out = []; foes = alive(S, 1 - sd); al = S.act[sd][1 - sl]; ms = u.mon.moves
    if (tid(u.mon.item or "").startswith("choice") or u.lock) and u.last in ms: ms = (u.last,)
    for x in ms:
        mv = tid(x); m = MOVES[mv]
        if mv in FIRST and not u.entered or u.taunt and m["cat"] == "Status" or mv in NEVER or mv == "tailwind" and S.tw[sd] and len(ms) > 1: continue
        if m["target"] in ("normal", "any", "adjacentFoe") and not is_spread(S, u, m): out += [("move", x, j) for j in foes]
        elif m["target"] == "adjacentAlly": out += [("move", x, 2)] if al and al.hp > 0 else []
        else: out.append(("move", x, None))
    if switches and not trapped(S, sd, u): out += [("switch", n.name, None) for n in S.bench[sd] if n.hp > 0]
    return out or [("move", ms[0], foes[0] if foes else None)]

def quick(S, sd, rng):
    """fast, imperfect policy for playouts: enough to give support moves their value"""
    A = [None, None]; plan = None
    for sl in alive(S, sd):
        u = S.act[sd][sl]; fo = 1 - sd; foes = alive(S, fo); al = S.act[sd][1 - sl]
        if not foes: continue
        ids = {tid(x): x for x in u.mon.moves}; locked = tid(u.mon.item or "").startswith("choice") and u.last
        dang = sum(threat(S, S.act[fo][j], fo, u) for j in foes) / max(u.hp, .02); r = rng.random
        def go(*c):
            for x in c:
                if x in ids: return ("move", ids[x], None)
        a = None
        if not locked:
            if "fakeout" in ids and u.entered and r() < .75 and not (S.ter == "Psychic"):
                j = max(foes, key=lambda j: threat(S, S.act[fo][j], fo, u) + threat(S, S.act[fo][j], fo, al or u)); a = ("move", ids["fakeout"], j)
            elif "tailwind" in ids and not S.tw[sd] and not S.tr and r() < .75: a = go("tailwind")
            elif "trickroom" in ids and r() < .8:
                mine = [abs(spd(S, x, sd)) for x in S.act[sd] + S.bench[sd] if x and x.hp > 0]; his = [abs(spd(S, S.act[fo][j], fo)) for j in foes]
                if (sum(mine) / len(mine) < sum(his) / len(his)) != bool(S.tr): a = go("trickroom")
            elif "auroraveil" in ids and S.wx == "Snow" and not S.scr[sd].get("veil") and r() < .8: a = go("auroraveil")
            elif set(ids) & REDIRECT and al and al.hp > 0 and r() < .55: a = go(*REDIRECT)
            elif set(ids) & PROTECT and not u.prot and dang >= 1 and r() < .35: a = go(*(PROTECT & set(ids)))
            elif "helpinghand" in ids and al and al.hp > 0 and r() < .35: a = go("helpinghand")
        if a is None and dang >= 1 and S.bench[sd] and r() < .1:
            i = best_in(S, sd)
            if i is not None and S.bench[sd][i].name != plan: plan = S.bench[sd][i].name; a = ("switch", plan, None)
        if a is None:
            best = (-1, None); ms = [tid(u.last)] if locked and tid(u.last) in attacks(u.mon) else attacks(u.mon)
            for mv in ms:
                m = MOVES[mv]; sp = is_spread(S, u, m); q = [min(1, hit(S, u, sd, S.act[fo][j], mv, sp and len(foes) > 1) * m["acc"] / 100 / max(S.act[fo][j].hp, .02)) for j in foes]
                if sp:
                    v = sum(q)
                    if m["target"] == "allAdjacent" and al and al.hp > 0: v -= 1.2 * min(1, hit(S, u, sd, al, mv, True) / max(al.hp, .02))
                    if v > best[0]: best = (v, ("move", ids[mv], None))
                else:
                    for j, x in zip(foes, q):
                        if x + (.3 if x >= 1 else 0) > best[0]: best = (x + (.3 if x >= 1 else 0), ("move", ids[mv], j))
            a = best[1] or rng.choice(legal(S, sd, sl))
        A[sl] = a
    return A

def refill(S, rng=None):
    for sd in (0, 1):
        for sl in (0, 1):
            u = S.act[sd][sl]
            if u is None or u.hp <= 0:
                S.act[sd][sl] = None; i = best_in(S, sd)
                if i is not None: enter(S, sd, sl, S.bench[sd].pop(i))

def start(mine, his):
    """mine/his: 4 Mons, leads first"""
    S = State(); S.bench = [[U(m) for m in mine[2:]], [U(m) for m in his[2:]]]
    ent = [(0, 0, U(mine[0])), (0, 1, U(mine[1])), (1, 0, U(his[0])), (1, 1, U(his[1]))]
    for sd, sl, u in ent: S.act[sd][sl] = u
    for sd, sl, u in sorted(ent, key=lambda q: -base_speed(q[2].mon)): b = dict(u.b); used = u.used; enter(S, sd, sl, u); u.b = {**b, **u.b}
    return S

def playout(mine, his, rng, turns=14):
    S = start(mine, his)
    for _ in range(turns):
        S, _p = resolve(S, [quick(S, 0, rng), quick(S, 1, rng)], rng)
        if not S.left(0) or not S.left(1): break
        refill(S)
    a, b = S.left(0), S.left(1)
    return .5 if a == b else float(a > b)

# ---------------------------------------------------------------- our decision
def decide(S, dist, top=10, keep=26, switch_cost=.12, mega=True, model=None):
    """dist = [ {action: p}, {action: p} ] for their two slots. Returns [(value, (action, action), slot)] best first;
    slot: which of ours Mega Evolves (None: neither, also when it could but should not). mega=False: we already did.
    model(S, their actions) -> dist of the turn after: with it, the best choices are also judged by our next turn."""
    d = [sorted(x.items(), key=lambda q: -q[1])[:7] if x else [(None, 1.)] for x in dist]
    joint = sorted(((p * q, (a, b)) for a, p in d[0] for b, q in d[1] if not (a and b and a[0] == b[0] == "switch" and a[1] == b[1])), key=lambda q: -q[0])[:top]
    Z = sum(p for p, _ in joint); joint = [(p / Z, a) for p, a in joint]
    ours = [(a, b) for a, b in product(legal(S, 0, 0), legal(S, 0, 1)) if not (a and b and a[0] == b[0] == "switch" and a[1] == b[1])]
    able = [sl for sl in alive(S, 0) if mega and S.act[0][sl].mon.mega and not S.act[0][sl].evo] if not any(u and u.evo for u in S.act[0] + S.bench[0]) else []
    ready = lambda o: [sl for sl in able if o[sl] and o[sl][0] == "move"]
    guard = lambda a: bool(a) and a[0] == "move" and tid(a[1]) in PROTECT
    cost = lambda o, m: switch_cost * sum(1 for a in o if a and a[0] == "switch") + .02 * sum(1 for a in o if guard(a)) + (W["hold"] if m is None and ready(o) else 0)
    last = S.left(0) == 1
    def val(o, js, m, slack=(1.,)):
        t = z = 0.; hold = {(0, sl) for sl in (0, 1) if sl != m}
        for k in slack:
            T = S.copy(); T.slack = k
            for p, h in js:
                s, pen = resolve(T, [o, h], hold=hold); v = evaluate(s)
                if last and any(map(guard, o)) and abs(v) < 6:          # our last Pokemon: Protect only moves the problem one turn, so look at that turn too
                    v = max(sum(q * (evaluate(a) - b) for q, g in js for a, b in [resolve(s, [n, g])]) for n in product(legal(s, 0, 0), legal(s, 0, 1)) if not any(map(guard, n))) if any(not any(map(guard, n)) for n in product(legal(s, 0, 0), legal(s, 0, 1))) else v
                t += p * (v - pen); z += p
        return t / z - cost(o, m)
    first = lambda o: next(iter(ready(o)), None); ours = [(o, first(o)) for o in ours]
    if len(ours) > keep:                                        # screen on the likeliest replies first
        ours = [(o, m) for _, o, m in sorted(((val(o, joint[:3], m), o, m) for o, m in ours), key=lambda q: -q[0])[:keep]]
    near = (1 - W["slack"], 1 + W["slack"]) if W["slack"] else (1.,)      # a Speed gap under about 12% says little about who moves first
    res = sorted(((val(o, joint, m, near), o, m) for o, m in ours), key=lambda q: -q[0])
    for _, o, m in res[:10]: res += [(val(o, joint, k, near), o, k) for k in (*ready(o), None) if ready(o) and k != m]      # the other one, or stay as it is
    res.sort(key=lambda q: -q[0])
    if model is None or not W["deep"] or len(res) < 2: return res
    return look(S, res, joint, model, cost, mega)

def look(S, res, joint, model, cost, mega):
    """second turn: for our best choices, play their likeliest replies, and then our best answer to what they would probably do next"""
    js = joint[:W["rep2"]]; z = sum(p for p, _ in js); out = []
    for v, o, m in res[:W["top2"]]:
        t = 0.; hold = {(0, sl) for sl in (0, 1) if sl != m}
        for p, h in js:
            s, pen = resolve(S, [o, h], hold=hold); refill(s); t += p / z * (_next(s, h, model, mega and m is None) - pen)
        out.append(((1 - W["deep"]) * v + W["deep"] * (t - cost(o, m)), o, m))
    out.sort(key=lambda q: -q[0]); low = out[-1][0] - res[W["top2"]][0] if len(res) > W["top2"] else 0.
    return out + [(v + min(0., low), o, m) for v, o, m in res[W["top2"]:]]

def _next(S, h, model, mega):
    if not S.left(0) or not S.left(1) or not alive(S, 0) or not alive(S, 1): return evaluate(S)
    d = [sorted(x.items(), key=lambda q: -q[1])[:4] if x else [(None, 1.)] for x in model(S, h)]
    js = sorted(((p * q, (a, b)) for a, p in d[0] for b, q in d[1] if not (a and b and a[0] == b[0] == "switch" and a[1] == b[1])), key=lambda q: -q[0])[:4]; z = sum(p for p, _ in js)
    def val(o, js, z):
        m = next((sl for sl in (0, 1) if mega and o[sl] and o[sl][0] == "move" and S.act[0][sl].mon.mega and not S.act[0][sl].evo), None); hold = {(0, sl) for sl in (0, 1) if sl != m}; t = 0.
        for p, g in js: s, pen = resolve(S, [o, g], hold=hold); t += p / z * (evaluate(s) - pen)
        return t - .12 * sum(1 for a in o if a and a[0] == "switch")
    ours = [(a, b) for a, b in product(legal(S, 0, 0), legal(S, 0, 1)) if not (a and b and a[0] == b[0] == "switch" and a[1] == b[1]) and not (a and b and a[0] == b[0] == "switch")]
    best = sorted(ours, key=lambda o: -val(o, js[:1], js[0][0]))[:6]
    return max(val(o, js, z) for o in best)
