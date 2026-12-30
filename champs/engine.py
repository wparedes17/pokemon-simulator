"""Damage engine for Champions (level 50, stat points). Expected damage, no crits.

Covers types, STAB, common items/abilities/weather. tests/check_damage.py compares it with @smogon/calc.
"""
from functools import lru_cache
from math import floor
from .dex import MOVES, ITEMS, NATURES, SPECIES, STATS, tid, effectiveness, species

WEATHER = {"Drought": "Sun", "Drizzle": "Rain", "Sand Stream": "Sand", "Snow Warning": "Snow",
           "Orichalcum Pulse": "Sun", "Desolate Land": "Sun", "Primordial Sea": "Rain"}
IMMUNE = {"Levitate": "Ground", "Eelevate": "Ground", "Earth Eater": "Ground", "Water Absorb": "Water", "Storm Drain": "Water",
          "Dry Skin": "Water", "Volt Absorb": "Electric", "Lightning Rod": "Electric", "Motor Drive": "Electric",
          "Sap Sipper": "Grass", "Flash Fire": "Fire", "Well-Baked Body": "Fire"}
ATE = {"Pixilate": "Fairy", "Aerilate": "Flying", "Refrigerate": "Ice", "Galvanize": "Electric", "Dragonize": "Dragon"}
MOLD = {"Mold Breaker", "Teravolt", "Turboblaze"}
FLAG_BOOST = {"Tough Claws": ("contact", 1.3), "Sharpness": ("slicing", 1.5), "Iron Fist": ("punch", 1.2),
              "Strong Jaw": ("bite", 1.5), "Mega Launcher": ("pulse", 1.5), "Punk Rock": ("sound", 1.3)}
PINCH = {"Overgrow": "Grass", "Blaze": "Fire", "Torrent": "Water", "Swarm": "Bug"}
# needs a turn / condition we do not model, or fails outside it
UNRELIABLE = {"focuspunch", "dreameater", "lastresort", "fakeout", "firstimpression", "belch", "counter", "mirrorcoat",
              "metalburst", "comeuppance", "finalgambit", "upperhand", "futuresight", "doomdesire", "steelroller", "spitup", "fling",
              "naturalgift", "burnup", "doubleshock", "synchronoise", "bide"}

class Mon:
    """One concrete set. spread is 'Nature:hp/atk/def/spa/spd/spe' in stat points."""
    __slots__ = ("name", "sp", "item", "ability", "moves", "nature", "pts", "stats", "usage")
    def __init__(self, name, item, ability, moves, spread, usage=0.0):
        self.sp = species(name); self.name = self.sp["name"]
        self.item, self.ability, self.moves, self.usage = item, ability, tuple(moves), usage
        self.nature, p = spread.split(":"); self.pts = tuple(int(x) for x in p.split("/"))
        up, dn = NATURES[self.nature]; self.stats = {}
        for s, v in zip(STATS, self.pts):
            b = self.sp["bs"][s]
            self.stats[s] = (1 if b == 1 else b + v + 75) if s == "hp" else \
                (b + v + 20) * (110 if s == up else 90 if s == dn else 100) // 100
    @property
    def base(self): return self.sp["base"]
    @property
    def mega(self): return self.sp["mega"]
    @property
    def spread(self): return f"{self.nature}:" + "/".join(map(str, self.pts))
    def __repr__(self): return self.name

def _r(x):                       # game rounding: half rounds down
    return floor(x) + (1 if x - floor(x) > .5 else 0)

def move_type(att, m, weather=None):
    if att.ability in ATE and m["type"] == "Normal" and m["name"] != "Weather Ball": return ATE[att.ability]
    if att.ability == "Liquid Voice" and "sound" in m["flags"]: return "Water"
    if m["name"] == "Weather Ball" and weather: return {"Sun": "Fire", "Rain": "Water", "Sand": "Rock", "Snow": "Ice"}[weather]
    return m["type"]

# besides stages, `boosts` may hold: rf / ls = turns of Reflect / Light Screen left (Aurora Veil: both); bp / bs = how much more (or less, in %)
# physical / special damage it takes than the set we assume, op / os = the same for the damage it does (learned in the match, see bulk.py)
LASTING = ("rf", "ls", "bp", "bs", "op", "os", "fallen"); BREAKS = {"brickbreak", "psychicfangs", "ragingbull"}
SCREEN = {"reflect": ("rf",), "lightscreen": ("ls",), "auroraveil": ("rf", "ls")}

def damage(att, dfn, move, weather=None, att_hp=1.0, def_hp=1.0, burned=False, roll=0.925, boosts=None):
    """HP removed by one use that hits (accuracy not included). boosts = {'atk':+1,...} attacker, {'def':-1} defender."""
    m = MOVES.get(tid(move))
    if not m or m["cat"] == "Status": return 0.0
    b = boosts or {}; A, D = att.ability, dfn.ability
    if A == "Mega Sol": weather = "Sun"
    if A in MOLD: D = None
    if m["damage"]:
        return 0.0 if effectiveness(m["type"], dfn.sp["types"]) == 0 else (50.0 if m["damage"] == "level" else float(m["damage"]))
    ty = move_type(att, m, weather); tys = dfn.sp["types"]; it, dit = tid(att.item or ""), tid(dfn.item or "")
    if m["name"] in ("Super Fang", "Ruination", "Nature's Madness"):
        return 0.0 if effectiveness(ty, tys) == 0 else dfn.stats["hp"] * def_hp / 2
    eff = effectiveness(ty, tys)
    if A in ("Scrappy", "Mind's Eye") and ty in ("Normal", "Fighting") and "Ghost" in tys:
        eff = effectiveness(ty, [t for t in tys if t != "Ghost"])
    if m["name"] == "Freeze-Dry" and "Water" in tys: eff *= 4
    if m["name"] == "Flying Press": eff *= effectiveness("Flying", tys)
    if eff == 0 or (D in IMMUNE and IMMUNE[D] == ty) or (ty == "Ground" and dit == "airballoon"): return 0.0
    if D == "Soundproof" and "sound" in m["flags"] or D == "Bulletproof" and "bullet" in m["flags"]: return 0.0
    if D == "Wonder Guard" and eff <= 1: return 0.0
    if m["pri"] > 0 and D in ("Dazzling", "Queenly Majesty", "Armor Tail"): return 0.0
    # base power
    bp = m["bp"]; n = m["name"]
    if n in ("Low Kick", "Grass Knot"):
        w = dfn.sp["weight"]; bp = 20 if w < 10 else 40 if w < 25 else 60 if w < 50 else 80 if w < 100 else 100 if w < 200 else 120
    elif n in ("Heavy Slam", "Heat Crash"):
        q = att.sp["weight"] / dfn.sp["weight"]; bp = 120 if q >= 5 else 100 if q >= 4 else 80 if q >= 3 else 60 if q >= 2 else 40
    elif n == "Gyro Ball": bp = min(150, 25 * dfn.stats["spe"] // att.stats["spe"] + 1)
    elif n == "Electro Ball":
        q = att.stats["spe"] // dfn.stats["spe"]; bp = [40, 60, 80, 120, 150][min(q, 4)]
    elif n in ("Eruption", "Water Spout", "Dragon Energy"): bp = max(1, int(150 * att_hp))
    elif n in ("Reversal", "Flail"):
        bp = next(p for t, p in ((.0417, 200), (.1042, 150), (.2083, 100), (.3542, 80), (.6875, 40), (9, 20)) if att_hp <= t)
    elif n == "Weather Ball" and weather: bp = 100
    elif n == "Acrobatics" and not att.item: bp = 110
    elif n == "Knock Off" and dfn.item and not dfn.mega: bp = bp * 1.5
    elif n in ("Return", "Frustration"): bp = 102
    elif n == "Last Respects": bp = 50 * (1 + min(5, b.get("fallen", 0)))          # fallen: how many on its side have fainted
    elif n in ("Hex", "Infernal Parade") and b.get("d_ill"): bp *= 2                # the target has a status
    if not bp: return 0.0
    mod = 1.0
    if A == "Technician" and bp <= 60: mod *= 1.5
    if A == "Supreme Overlord": mod *= 1 + .1 * min(5, b.get("fallen", 0))
    if A in ATE and m["type"] == "Normal": mod *= 1.2
    if A in FLAG_BOOST and FLAG_BOOST[A][0] in m["flags"]: mod *= FLAG_BOOST[A][1]
    if A == "Sheer Force" and m["secondary"]: mod *= 1.3
    if A == "Reckless" and (m["recoil"] or m["crash"]): mod *= 1.2
    if A == "Sand Force" and weather == "Sand" and ty in ("Rock", "Ground", "Steel"): mod *= 1.3
    if (A == "Fairy Aura" or dfn.ability == "Fairy Aura") and ty == "Fairy": mod *= 1.33
    if ITEMS.get(it, {}).get("boost") == ty: mod *= 1.2
    if it == "punchingglove" and "punch" in m["flags"]: mod *= 1.1
    if (it == "muscleband" and m["cat"] == "Physical") or (it == "wiseglasses" and m["cat"] == "Special"): mod *= 1.1
    if D == "Dry Skin" and ty == "Fire": mod *= 1.25
    if weather in ("Rain", "Sand", "Snow") and n in ("Solar Beam", "Solar Blade"): mod *= .5
    bp = max(1, _r(bp * mod))
    # stats
    phys = m["cat"] == "Physical"
    a_s = m["offStat"] or ("atk" if phys else "spa"); d_s = m["defStat"] or ("def" if phys else "spd")
    st = lambda k: (2 + k) / 2 if k >= 0 else 2 / (2 - k)
    src = dfn if m["offFrom"] == "target" else att
    a = floor(src.stats[a_s] * st(0 if D == "Unaware" else b.get(a_s, 0)))
    d = floor(dfn.stats[d_s] * st(0 if A == "Unaware" else b.get("d_" + d_s, 0)))
    am = 1.0
    if A in ("Huge Power", "Pure Power") and phys: am *= 2
    if A == "Hustle" and phys: am *= 1.5
    if A == "Solar Power" and weather == "Sun" and not phys: am *= 1.5
    if A == "Water Bubble" and ty == "Water": am *= 2
    if A in PINCH and PINCH[A] == ty and att_hp <= 1 / 3: am *= 1.5
    if A == "Guts" and burned: am *= 1.5
    if A in ("Steelworker", "Dragon's Maw", "Rocky Payload", "Transistor", "Fire Mane"):
        t, k = {"Fire Mane": ("Fire", 1.5), "Steelworker": ("Steel", 1.5), "Dragon's Maw": ("Dragon", 1.5), "Rocky Payload": ("Rock", 1.5), "Transistor": ("Electric", 1.3)}[A]
        if t == ty: am *= k
    if (it == "choiceband" and phys) or (it == "choicespecs" and not phys): am *= 1.5
    if it == "lightball" and att.base == "Pikachu": am *= 2
    if D == "Thick Fat" and ty in ("Fire", "Ice"): am *= .5
    if D in ("Heatproof", "Water Bubble") and ty == "Fire" or D == "Purifying Salt" and ty == "Ghost": am *= .5
    a = max(1, _r(a * am)); dm = 1.0
    if weather == "Sand" and "Rock" in tys and d_s == "spd": d = floor(d * 1.5)
    if weather == "Snow" and "Ice" in tys and d_s == "def": d = floor(d * 1.5)
    if D == "Fur Coat" and d_s == "def": dm *= 2
    if dit == "assaultvest" and d_s == "spd": dm *= 1.5
    d = max(1, _r(d * dm))
    dmg = floor(floor(22 * bp * a / d) / 50) + 2
    if weather == "Sun" and ty in ("Fire", "Water"): dmg = _r(dmg * (1.5 if ty == "Fire" else .5))
    if weather == "Rain" and ty in ("Fire", "Water"): dmg = _r(dmg * (1.5 if ty == "Water" else .5))
    if m["willCrit"] and D not in ("Shell Armor", "Battle Armor"): dmg = floor(dmg * (2.25 if A == "Sniper" else 1.5))
    dmg = floor(dmg * roll)
    if ty in att.sp["types"] or A in ("Protean", "Libero"): dmg = _r(dmg * (2 if A == "Adaptability" else 1.5))
    dmg = floor(dmg * eff)
    if burned and phys and A != "Guts" and n != "Facade": dmg = floor(dmg / 2)
    f = 1.0
    if D in ("Multiscale", "Shadow Shield") and def_hp >= 1: f *= .5
    if D in ("Filter", "Solid Rock", "Prism Armor") and eff > 1: f *= .75
    if A == "Neuroforce" and eff > 1: f *= 1.25
    if A == "Tinted Lens" and eff < 1: f *= 2
    if D == "Aura Guard" and "contact" in m["flags"]: f *= .5
    if D == "Ice Scales" and not phys: f *= .5
    if D == "Punk Rock" and "sound" in m["flags"]: f *= .5
    if D == "Fluffy": f *= (.5 if "contact" in m["flags"] else 1) * (2 if ty == "Fire" else 1)
    if it == "expertbelt" and eff > 1: f *= 1.2
    if it == "lifeorb" and A != "Magic Guard": f *= 1.3
    if ITEMS.get(dit, {}).get("resist") == ty and (eff > 1 or ty == "Normal"): f *= .5
    if b.get("d_rf" if phys else "d_ls") and not m["willCrit"] and A != "Infiltrator" and tid(n) not in BREAKS: f *= .5
    f *= (1 + b.get("d_bp" if phys else "d_bs", 0) / 100) * (1 + b.get("op" if phys else "os", 0) / 100)
    dmg = max(1, _r(dmg * f)); h = m["multihit"]
    if n == "Triple Axel": dmg *= 6      # 20 + 40 + 60
    elif h: dmg *= h if isinstance(h, int) else (5 if A == "Skill Link" else 3.1)
    elif A == "Parental Bond": dmg *= 1.25
    return float(dmg)

def react(d, m, ty):
    """stages the Pokemon d gets when the move m (of type ty) hits it and leaves it standing: {stat: stages}"""
    a = d.ability; phys = m["cat"] == "Physical"
    if a == "Stamina": return {"def": 1}
    if a == "Weak Armor": return {"def": -1, "spe": 2} if phys else {}
    if a == "Thermal Exchange": return {"atk": 1} if ty == "Fire" else {}
    if a == "Justified": return {"atk": 1} if ty == "Dark" else {}
    if a == "Rattled": return {"spe": 1} if ty in ("Dark", "Bug", "Ghost") else {}
    if a == "Water Compaction": return {"def": 2} if ty == "Water" else {}
    if a == "Steam Engine": return {"spe": 6} if ty in ("Fire", "Water") else {}
    return {}

def field_weather(x, y):
    """Slower setter wins when both set weather on entry."""
    w = [(m.stats["spe"], WEATHER[m.ability]) for m in (x, y) if m.ability in WEATHER]
    return min(w)[1] if w else None

def speed(m, weather=None):
    s = m.stats["spe"]
    if tid(m.item or "") == "choicescarf": s = floor(s * 1.5)
    if (weather, m.ability) in {("Sun", "Chlorophyll"), ("Rain", "Swift Swim"), ("Sand", "Sand Rush"), ("Snow", "Slush Rush")}: s *= 2
    return s

def staged_speed(m, weather, boosts, status=""):
    k = dict(boosts).get("spe", 0); return speed(m, weather) * ((2 + k) / 2 if k >= 0 else 2 / (2 - k)) * (.5 if status == "par" else 1)

def priority(att, m, hp=1.0):
    p = m["pri"]
    if att.ability == "Prankster" and m["cat"] == "Status": p += 1
    if att.ability == "Gale Wings" and m["type"] == "Flying" and hp >= 1: p += 1
    if att.ability == "Triage" and m["drain"]: p += 3
    return p

def usable(m):
    return m["cat"] != "Status" and tid(m["name"]) not in UNRELIABLE

def instant(att, m, weather=None):
    """a two-turn move that needs only one: Power Herb, sun for Solar Beam, rain for Electro Shot"""
    return tid(att.item or "") == "powerherb" or weather == "Sun" and "Solar" in m["name"] or weather == "Rain" and m["name"] == "Electro Shot"

CHARGE_UP = {"electroshot", "meteorbeam"}          # Sp. Atk +1 while they charge, before the hit

def move_table(att, dfn, weather=None, att_hp=1.0, def_hp=1.0, **kw):
    """[(move name, expected fraction of defender max HP incl. accuracy, priority)]"""
    out = []
    for mv in att.moves:
        m = MOVES.get(tid(mv))
        if not m or not usable(m): continue
        k = {**kw, "boosts": {**(kw.get("boosts") or {}), "spa": min(6, (kw.get("boosts") or {}).get("spa", 0) + 1)}} if tid(mv) in CHARGE_UP else kw
        d = damage(att, dfn, mv, weather, att_hp, def_hp, **k) * m["acc"] / 100
        if m["charge"] and not instant(att, m, weather) or m["recharge"]: d /= 2
        out.append((mv, d / dfn.stats["hp"], priority(att, m, att_hp)))
    return out

def heals(m, weather=None):
    """share of its HP that a status move gives back"""
    if not m["heal"] or m["cat"] != "Status": return 0.
    if weather and tid(m["name"]) in ("synthesis", "moonlight", "morningsun"): return 2 / 3 if weather == "Sun" else 1 / 4
    return m["heal"][0] / m["heal"][1]

@lru_cache(maxsize=None)
def _prep(x):
    """(healing moves, moves that raise its own stats) of a Pokemon that is free to use them"""
    if tid(x.item or "").startswith("choice") or tid(x.item or "") == "assaultvest": return (), ()
    ms = [MOVES[tid(q)] for q in x.moves if tid(q) in MOVES]; ms = [m for m in ms if m["cat"] == "Status" and m["target"] in ("self", "allies", "adjacentAllyOrSelf")]
    return tuple(m for m in ms if m["heal"] and tid(m["name"]) != "rest"), tuple(m for m in ms if m["boosts"] and x.ability != "Contrary")

def _prepare(x, y, hp, foe_hp, own, his, b, w):
    """the healing or boosting move x would rather use than its best attack `own`, or None. own, his: (move, expected damage, priority)"""
    H, U = _prep(x); inc = his[1]
    if own[1] >= foe_hp: return None
    for m in H:
        q = heals(m, w)
        if inc < .95 * q and hp <= 1.05 - q and (hp <= .5 or hp <= 2 * inc): return m
    if own[1] * 2 >= foe_hp or inc >= hp / 3: return None
    atk = {MOVES[tid(own[0])]["offStat"] or ("atk" if MOVES[tid(own[0])]["cat"] == "Physical" else "spa")} if own[0] else set()
    atk |= {MOVES[tid(q)]["offStat"] for q in x.moves if tid(q) in MOVES and MOVES[tid(q)]["offStat"]}
    if his[0]: z = MOVES[tid(his[0])]; atk.add(z["defStat"] or ("def" if z["cat"] == "Physical" else "spd"))
    return next((m for m in U if any(v > 0 and k in atk and b.get(k, 0) < 6 for k, v in m["boosts"].items())), None)

@lru_cache(maxsize=None)
def fight(x, y, hx=1.0, hy=1.0, bx=(), by=(), sx="", sy="", fresh=True, wx="auto", wt=99, nx=0, ny=0, lx=None, tr=0):
    """`duel`, but a side that can heal or raise its stats may do so when it pays: each side takes the better of the two plans"""
    a = 0 if lx else bool(any(_prep(x))); b = bool(any(_prep(y))); R = [[duel(x, y, hx, hy, bx, by, sx, sy, fresh, wx, wt, nx, ny, lx, tr, i + 2 * j) for j in range(1 + b)] for i in range(1 + a)]
    return .5 * (max(map(min, R)) + min(max(r[j] for r in R) for j in range(1 + b)))

@lru_cache(maxsize=None)
def duel(x, y, hx=1.0, hy=1.0, bx=(), by=(), sx="", sy="", fresh=True, wx="auto", wt=99, nx=0, ny=0, lx=None, tr=0, plan=0):
    """1v1, both attacking (plan: 1 = x also heals and boosts, 2 = y does, 3 = both). Returns [-1,1]: >0 x wins, size = HP fraction the winner keeps.
    Mid-battle: hx/hy HP, bx/by stat stages as sorted tuples, sx/sy status ('brn', 'par', 'psn', 'tox'), fresh=False,
    wx/wt the weather and its turns left ('auto': whatever these two set), nx/ny turns already badly poisoned, lx the move a Choice item
    already locks x into, tr turns of Trick Room left."""
    from .effects import end_turn, retyped, type_after, LIBERO
    w = field_weather(x, y) if wx == "auto" else wx; hp = [hx, hy]; sts = [sx, sy]; mons = [x, y]; ticks = [nx, ny]; sash = [False, False]; berry = [False, False]
    boost = [dict(bx), dict(by)]
    for i in (0, 1) if fresh else ():
        o = mons[1 - i]
        if mons[i].ability == "Intimidate" and o.ability not in ("Clear Body", "White Smoke", "Hyper Cutter", "Inner Focus", "Oblivious", "Own Tempo", "Scrappy", "Mirror Armor", "Full Metal Body"):
            k = 1 if o.ability in ("Defiant", "Contrary", "Guard Dog") else -1
            boost[1 - i]["atk"] = boost[1 - i].get("atk", 0) + k
            if o.ability == "Competitive": boost[1 - i] = {"spa": 2, "atk": -1}
    burnt = [s == "brn" for s in sts]
    disguise = [m.ability == "Disguise" for m in mons]
    locked = [lx, None]
    for turn in range(12):
        if turn >= wt: w = None
        for b in boost:
            for k in ("rf", "ls"):
                if b.get(k) and turn >= b[k]: b[k] = 0
        choice = []
        for i in (0, 1):
            t = move_table(mons[i], mons[1 - i], w, hp[i], hp[1 - i], burned=burnt[i], boosts={**boost[i], **{"d_" + k: v for k, v in boost[1 - i].items()}, **({"d_ill": 1} if sts[1 - i] or burnt[1 - i] else {})})
            if locked[i]: t = [q for q in t if q[0] == locked[i]] or ([] if lx and i == 0 else t)
            if not t: choice.append((None, 0.0, 0)); continue
            ko = [q for q in t if q[1] >= hp[1 - i]]
            best = max(ko, key=lambda q: (q[2], q[1])) if ko else max(t, key=lambda q: q[1])
            choice.append(best)
            if tid(mons[i].item or "").startswith("choice"): locked[i] = best[0]
        prep = [_prepare(mons[i], mons[1 - i], hp[i], hp[1 - i], choice[i], choice[1 - i], boost[i], w) if plan >> i & 1 else None for i in (0, 1)]
        for i in (0, 1):
            if prep[i]: choice[i] = (choice[i][0], 0., 0)
        v = [staged_speed(mons[i], w, boost[i], sts[i]) for i in (0, 1)]
        order = sorted((0, 1), key=lambda i: (-choice[i][2], v[i] if turn < tr else -v[i]))
        tie = choice[0][2] == choice[1][2] and v[0] == v[1]
        for i in order:
            j = 1 - i; mv, d, _p = choice[i]
            if hp[i] <= 0: continue
            if prep[i]:
                hp[i] = min(1, hp[i] + heals(prep[i], w))
                for s, v in (prep[i]["boosts"] or {}).items(): boost[i][s] = max(-6, min(6, boost[i].get(s, 0) + v))
                continue
            if mv is None: continue
            if mons[i].ability in LIBERO: mons[i] = retyped(mons[i], type_after(mons[i], mv, w))
            if disguise[j] and d > 0: disguise[j] = False; d = .125
            full = hp[j] >= 1
            if d >= hp[j] and full and not sash[j] and (tid(mons[j].item or "") == "focussash" or mons[j].ability == "Sturdy") and not MOVES[tid(mv)]["multihit"]:
                sash[j] = True; dealt = hp[j] - .01; hp[j] = .01
            else: dealt = min(d, max(hp[j], 0)); hp[j] -= d
            m = MOVES[tid(mv)]; scale = mons[j].stats["hp"] / mons[i].stats["hp"]
            if m["drain"]: hp[i] = min(1, hp[i] + dealt * scale * m["drain"][0] / m["drain"][1])
            if m["recoil"] and mons[i].ability not in ("Rock Head", "Magic Guard"): hp[i] -= dealt * scale * m["recoil"][0] / m["recoil"][1]
            if tid(mons[i].item or "") == "lifeorb" and mons[i].ability not in ("Magic Guard", "Sheer Force"): hp[i] -= .1
            if m["selfdestruct"]: hp[i] = 0
            if m["crash"] and mons[i].ability != "Magic Guard": hp[i] -= .5 * (1 - m["acc"] / 100 if d > 0 else 1)      # High Jump Kick
            if "contact" in m["flags"] and mons[i].ability != "Magic Guard":
                hp[i] -= (1 / 8 if mons[j].ability in ("Rough Skin", "Iron Barbs") else 0) + (1 / 6 if tid(mons[j].item or "") == "rockyhelmet" else 0)
            if mons[j].ability == "Spicy Spray" and "Fire" not in mons[i].sp["types"]: burnt[i] = True
            if m["selfBoost"] and mons[i].ability != "Contrary":
                for s, v in m["selfBoost"].items(): boost[i][s] = max(-6, min(6, boost[i].get(s, 0) + v))
            if hp[j] > 0 and hp[j] <= .5 and not berry[j] and tid(mons[j].item or "") == "sitrusberry": hp[j] += .25; berry[j] = True
            if d > 0 and hp[j] > 0:
                for s, v in react(mons[j], m, move_type(mons[i], m, w)).items(): boost[j][s] = max(-6, min(6, boost[j].get(s, 0) + v))
            if min(hp) <= 0: break
        if tie and min(hp) <= 0: return 0.0
        if min(hp) <= 0: break
        for i in (0, 1):
            bad = sts[i] == "tox"; hp[i], sts[i] = end_turn(mons[i], hp[i], "brn" if burnt[i] else sts[i], ticks[i], w); ticks[i] += bad; burnt[i] = sts[i] == "brn"
        if min(hp) <= 0: break
    a, b = max(hp[0], 0), max(hp[1], 0)
    if a and b: return .5 * (a - b)          # nobody breaks through: half credit
    return a - b
