"""Side effects that are not in data/dex.json: chances that an attack poisons, burns, makes flinch or changes stats; residual
damage; entry hazards; weather; type-changing abilities.

Chances are the game's own numbers. They were compared with 6000 Champions replays (for example Gunk Shot: 30% in the table,
25% of 232 hits seen). Where Champions is clearly different (Moonblast, Iron Head, Dire Claw, Rock Slide, Dark Pulse) the table follows the replays.
"""
from functools import lru_cache
from .dex import MOVES, species, tid
from .engine import Mon, WEATHER, move_type

STATUS_CHANCE = {m: (s, p) for s, p, ms in (
    ("psn", .3, "gunkshot sludgebomb poisonjab"), ("psn", .1, "sludgewave crosspoison"), ("psn", 1., "mortalspin"), ("psn", .5, "barbbarrage"), ("tox", .5, "poisonfang"), ("psn", .2, "shellsidearm"),
    ("brn", .3, "scald lavaplume blazekick scorchingsands"), ("brn", .2, "matchagotcha"), ("brn", .1, "flamethrower fireblast heatwave firepunch firefang flareblitz pyroball"), ("brn", 1., "inferno"), ("brn", .3, "infernalparade"),
    ("par", .3, "bodyslam discharge bounce thunder"), ("par", .1, "thunderbolt thunderpunch thunderfang volttackle"), ("par", 1., "nuzzle zapcannon"),
    ("frz", .1, "icebeam blizzard icepunch icefang")) for m in ms.split()}
STATUS_CHANCE["blazekick"] = ("brn", .1); STATUS_CHANCE["direclaw"] = ("psn", .33)      # Dire Claw: poison, paralysis or sleep, a third each
FLINCH = {m: p for p, ms in ((1., "fakeout"), (.3, "airslash iciclecrash bite zingzap"), (.2, "waterfall dragonrush zenheadbutt darkpulse rockslide extrasensory"), (.1, "ironhead firefang icefang thunderfang")) for m in ms.split()}
DROP = {m: ({s: -k}, p) for s, k, p, ms in (                             # stat changes on the target
    ("spa", 1, 1., "snarl strugglebug mysticalfire spiritbreak skittersmack"), ("spa", 1, .1, "moonblast"), ("spa", 1, .5, "mistball"),
    ("spd", 1, .1, "earthpower psychic flashcannon energyball focusblast bugbuzz"), ("spd", 1, .2, "shadowball"), ("spd", 1, .5, "lusterpurge"), ("spd", 2, 1., "acidspray luminacrash"), ("spd", 1, 1., "appleacid"),
    ("def", 1, .2, "liquidation crunch"), ("def", 1, .5, "razorshell crushclaw"), ("def", 1, .3, "irontail"), ("def", 1, 1., "firelash gravapple"),
    ("atk", 1, .1, "playrough"), ("atk", 1, 1., "lunge breakingswipe tropkick chillingwater bittermalice"),
    ("spe", 1, 1., "rocktomb icywind electroweb mudshot lowsweep bulldoze drumbeating pounce")) for m in ms.split()}
RAISE = {m: ({s: 1}, p) for s, p, ms in (("spa", 1., "torchsong"), ("spa", .5, "fierydance"), ("spa", .7, "chargebeam"), ("spe", 1., "flamecharge trailblaze aquastep aurawheel rapidspin"), ("atk", .2, "meteormash"), ("def", .1, "steelwing")) for m in ms.split()}
CONTACT = {"Static": "par", "Flame Body": "brn", "Poison Point": "psn"}          # 30% on the attacker

STATUS_MOVE = {"willowisp": "brn", "thunderwave": "par", "toxic": "tox", "spore": "slp", "sleeppowder": "slp", "hypnosis": "slp", "yawn": "slp", "glare": "par", "stunspore": "par", "poisonpowder": "psn"}
WEATHER_MOVE = {"sunnyday": "Sun", "raindance": "Rain", "sandstorm": "Sand", "snowscape": "Snow", "chillyreception": "Snow"}
PROTECT = {"protect", "detect", "spikyshield", "kingsshield", "banefulbunker", "silktrap", "burningbulwark", "obstruct"}
PIVOT = {k for k, m in MOVES.items() if m["selfSwitch"]}
EXIT = {"Emergency Exit", "Wimp Out"}                                   # leaves when a hit takes it from above half HP to half or less
SPIN = {"rapidspin", "mortalspin", "tidyup"}
ROUGH = {"Rough Skin": 1 / 8, "Iron Barbs": 1 / 8}
ORB = {"toxicorb": "tox", "flameorb": "brn"}
SHIELD = {"spikyshield": (1 / 8, None, None), "banefulbunker": (0, "psn", None), "burningbulwark": (0, "brn", None), "kingsshield": (0, None, "atk"), "silktrap": (0, None, "spe")}      # what a contact move costs when it hits one: HP, status, -1 stage
LIBERO = ("Libero", "Protean")
# two-turn moves that make the user unreachable in between, and the few moves that still hit it (x2: double damage)
AWAY = {"phantomforce": "gone (Phantom Force)", "shadowforce": "gone (Shadow Force)", "dig": "underground (Dig)", "dive": "underwater (Dive)", "fly": "up in the air (Fly)", "bounce": "up in the air (Bounce)"}
_SKY = {"thunder": 1, "hurricane": 1, "gust": 2, "twister": 2, "skyuppercut": 1, "smackdown": 1, "thousandarrows": 1}
STILL_HITS = {"dig": {"earthquake": 2, "magnitude": 2, "fissure": 1}, "dive": {"surf": 2, "whirlpool": 2}, "fly": _SKY, "bounce": _SKY}

def reach(a, d, move, up):
    """damage factor of a move against a Pokemon in the middle of the two-turn move `up`: 0 = it cannot be hit"""
    if up not in AWAY or "No Guard" in (a.ability, d.ability): return 1
    k = tid(move["name"]); return 1 if k == "toxic" and "Poison" in a.sp["types"] else STILL_HITS.get(up, {}).get(k, 0)

SPIKES = (0, 1 / 8, 1 / 6, 1 / 4)
POISON = ("psn", "tox")

def _copy(m):
    x = object.__new__(Mon)
    for k in Mon.__slots__: setattr(x, k, getattr(m, k))
    return x

@lru_cache(maxsize=None)
def retyped(m, ty):
    """the same Pokemon after Libero / Protean: one type, and the ability is used up until it leaves"""
    if not ty: return m
    x = _copy(m); x.sp = {**m.sp, "types": [ty]}; x.ability = "Libero (used)"; return x

@lru_cache(maxsize=None)
def holding(m, item):
    """the same Pokemon with another item ('' = none). None: keep the one we assume. Mega Stones never change"""
    if item is None or m.mega or tid(item) == tid(m.item or ""): return m
    x = _copy(m); x.item = item; return x

@lru_cache(maxsize=None)
def able(m, ability):
    """the same Pokemon with the ability the match has shown; a Mega keeps its own. 'Disguise (busted)': used up"""
    if not ability or m.ability == ability or m.mega: return m
    x = _copy(m); x.ability = ability; return x
BUSTED = "Disguise (busted)"
def busted(m): return able(m, BUSTED) if m.ability == "Disguise" else m

ASLEEP = ("slp", "frz")
def awake(st, lost):
    """chance that it acts this turn. lost: turns already lost to this sleep. Champions: asleep for one turn (1 in 3) or two"""
    return (0., 1 / 3, 1.)[min(2, lost)] if st == "slp" else (.25, .25, 1.)[min(2, lost)] if st == "frz" else .875 if st == "par" else 1.

def choice(m): return tid(m.item or "").startswith("choice")

def end_turn(m, hp, st, n, weather):
    """(HP, status) after poison, burn, sand, Leftovers, Poison Heal and the Orbs"""
    hp = min(1, hp - residual(m, st, n, weather)); z = ORB.get(tid(m.item or ""))
    return hp, z if z and not st and hp > 0 and not immune(z, m) else st

@lru_cache(maxsize=None)
def entry_ability(m, evolved=False):
    """the ability it has when it comes in: a Mega that has not evolved yet still has its first one"""
    if not m.mega or evolved: return m.ability
    from .sets import stats
    ab = stats()["pokemon"].get(m.sp["from"], {}).get("abilities"); return max(ab, key=ab.get) if ab else species(m.sp["from"])["abilities"][0]

def type_after(m, move, weather):
    """type the user takes when it uses this move, or None"""
    return move_type(m, MOVES[tid(move)], weather) if m.ability in LIBERO else None

def grounded(m): return not ("Flying" in m.sp["types"] or m.ability in ("Levitate", "Eelevate") or tid(m.item or "") == "airballoon")

def immune(st, m, move=None, weather=None, user=None):
    """this status cannot stick"""
    t, a = m.sp["types"], m.ability
    if a in ("Purifying Salt", "Comatose", "Good as Gold") and (a != "Good as Gold" or move and move["cat"] == "Status"): return True
    if move and move["cat"] == "Status" and a == "Magic Bounce": return True
    if move and "powder" in move["flags"] and "Grass" in t: return True
    if a == "Leaf Guard" and weather == "Sun": return True
    if st in POISON: return a in ("Immunity", "Pastel Veil") or bool(set(t) & {"Poison", "Steel"}) and not (user and user.ability == "Corrosion")
    if st == "brn": return "Fire" in t or a in ("Water Veil", "Water Bubble", "Thermal Exchange")
    if st == "par": return "Electric" in t or a == "Limber" or bool(move and move["type"] == "Electric" and "Ground" in t)
    if st == "slp": return a in ("Insomnia", "Vital Spirit", "Sweet Veil")
    if st == "frz": return "Ice" in t or a == "Magma Armor" or weather == "Sun"
    return False

def entry_weather(m, evolved):
    """weather set when it comes in: a Mega that has not evolved yet still has its first ability"""
    if not m.mega or evolved: return WEATHER.get(m.ability)
    return next((WEATHER[a] for a in species(m.sp["from"])["abilities"] if a in WEATHER), None)

def enter_hazards(m, hp, st, rocks, spikes, tspikes, eff):
    """(HP, status, toxic spikes left) after coming in"""
    if tid(m.item or "") == "heavydutyboots": return hp, st, tspikes
    if m.ability != "Magic Guard": hp -= (eff("Rock", m.sp["types"]) / 8 if rocks else 0) + (SPIKES[min(3, int(spikes))] if grounded(m) else 0)
    if tspikes and grounded(m):
        if "Poison" in m.sp["types"]: tspikes = 0
        elif not st and not immune("psn", m): st = "tox" if tspikes > 1 else "psn"
    return hp, st, tspikes

def residual(m, st, n, weather):
    """HP lost (+) or gained (-) at the end of a turn. n: turns already spent badly poisoned"""
    d = -1 / 16 if tid(m.item or "") == "leftovers" else 0.
    if m.ability == "Poison Heal" and st in POISON: return d - 1 / 8
    if m.ability == "Magic Guard": return d
    if st == "psn": d += 1 / 8
    elif st == "tox": d += min(15, n + 1) / 16
    elif st == "brn": d += 1 / 16
    if weather == "Sand" and not set(m.sp["types"]) & {"Rock", "Ground", "Steel"} and m.ability not in ("Overcoat", "Sand Rush", "Sand Force", "Sand Veil"): d += 1 / 16
    return d
