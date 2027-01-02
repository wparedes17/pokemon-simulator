"""Learning from the damage we see, sleep and Yawn, Disguise, Sturdy, misses, KO chances.   python tests/check_seen.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
for f in ("stats.json", "battle_model.json", "seen_items.json", "hidden_items.json"):
    if (root / "data" / f).exists(): shutil.copy(root / "data" / f, tmp)
shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
def advice(s): return {w: v for v, _, w in decide(s.S, s.md)[0]}
def only(s, *a):
    old = s.md.predict; s.md.predict = lambda *z, **k: ({a: 1.}, {}, None)
    try: return advice(s)
    finally: s.md.predict = old
O = "Heatran,Mawile,Latias,Hippowdon,Archaludon,Mimikyu"; P = "Dragonite-Mega,Cinderace,Primarina"
# --- a stat drop of our own only comes with a hit
s = match(O, P, "Latias", "Draco Meteor / Mist Ball / 72 40 / me mega"); ok(s.S["b_me"] == {"spa": -2}, "hit")
s = match(O, P, "Latias", "Draco Meteor / Mist Ball / 72 100 / me mega"); ok(not s.S["b_me"], "no HP lost: it missed"); s.say("Draco Meteor / switch Mawile / 72 100"); ok(not s.S["b_me"], "immune")
s = match(O, P, "Latias", "Draco Meteor / Mist Ball / 72 100 / me mega, me missed, me spa-1"); ok(s.S["b_me"] == {"spa": -1}, "told, and Mist Ball lowered it")
s = match(O, P, "Latias", "Draco Meteor / Recover / 100 100 / me mega"); ok(s.S["b_me"] == {"spa": -2}, "they healed: it may have hit")
# --- bulk is learned while they heal, boost or stand in sand
H = "Hippowdon,Metagross,Cinderace,Rotom-Wash,Basculegion,Lucario"
seen = lambda s, n="Hippowdon": s.S["hit"].get(n, {})
s = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 78 / me mega"); ok(len(seen(s).get("takes spec", ())) == 1, "sand does not hide it")
s = match(H, P, "Hippowdon", "Flamethrower / - / 100 45 / me mega", "Flamethrower / Slack Off / 100 68"); ok(len(seen(s)["takes spec"]) == 2, "healing: order does not matter under 50%")
a = match(H, P, "Hippowdon", "Flamethrower / - / 100 78 / me mega", "Flamethrower / Slack Off / 100 78"); ok(len(seen(a)["takes spec"]) == 1, "healed to 100%: we cannot know"); a = match(H, P, "Hippowdon", "Flamethrower / - / 100 78 / me mega", "Flamethrower / Slack Off / 100 78 / first opp"); ok(len(seen(a)["takes spec"]) == 2, "unless we know who moved first")
lo = lambda s, m: {x: (l + h) / 2 for x, l, h in hits(s.S)}[m]
weak = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 60 / me mega"); hard = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 80 / me mega"); ok(lo(weak, "Draco Meteor") > 1.15 * lo(hard, "Draco Meteor"), "the next number follows what we saw")
crit = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 60 / me mega, me crit"); ok(lo(crit, "Draco Meteor") < lo(weak, "Draco Meteor"), "a critical hit is not weakness")
s = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 100 / me mega, me missed"); ok(not seen(s), "a miss teaches nothing")
B = "Basculegion,Archaludon,Garchomp,Metagross,Hatterene,Baxcalibur"
s = match(B, "Primarina,Cinderace,Dragonite-Mega", "Basculegion", "Moonblast / Last Respects / 0 45"); ok(isinstance(seen(s, "Basculegion")["does phys"][0], tuple), "a KO says 'at least'"); ok(lasting(s.S, "foe", "Basculegion", s._foe(s.S, "Basculegion")).get("op", 0) > 0, "so it hits harder than expected"); ok(K.factor(s._foe(s.S, "Basculegion"), "does", "phys", (("ge", 1.4), 1.5)) > 1.3 > K.factor(s._foe(s.S, "Basculegion"), "does", "phys", (1.5,)), "twice is no accident")
s = match(B, "Cinderace,Primarina,Dragonite-Mega", "Garchomp", "switch Primarina / Earthquake / 60 100"); ok("does phys" in seen(s, "Garchomp"), "also the hit that lands on a switch")
s = match(B, "Primarina,Cinderace,Dragonite-Mega", "Garchomp", "Moonblast / Earthquake / 61 40 / me ate"); z = next(m for m in load_team() if m.name == "Primarina"); e = damage(s._foe(s.S), z, "Earthquake", roll=.925) / z.stats["hp"]; ok(s.S["sets"]["Primarina"].item == "" and abs(seen(s, "Garchomp")["does phys"][0] - .64 / e) < .02, "berry: 25% more damage than it looks")
# --- sleep
s = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 78 / me mega"); ok(s.S["st_me"].get("Dragonite-Mega") == "ywn", "drowsy"); s.say("Flamethrower / Earthquake / 100 60"); ok(s.S["st_me"]["Dragonite-Mega"] == "slp", "asleep one turn later")
x = advice(s); s.say("Draco Meteor / Earthquake / 100 66"); ok(s.S["st_me"]["Dragonite-Mega"] == "slp" and not s.S["b_me"] and s.S["nap"] == {("me", "Dragonite-Mega"): 1}, "still asleep: the move does not count")
s.say("- / Earthquake / 100 72"); ok(s.S["nap"] == {("me", "Dragonite-Mega"): 2}, "two turns lost"); y = advice(s); ok(max(y.values()) - min(y.values()) > .1, "it acts next turn, so its moves differ again"); s.say("Draco Meteor / Earthquake / 100 5"); ok(not s.S["st_me"]["Dragonite-Mega"] and s.S["b_me"] == {"spa": -2}, "awake")
s = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 78 / me mega", "switch Primarina / Earthquake / 50 78", "switch Dragonite / Earthquake / 100 78"); ok(not s.S["st_me"].get("Dragonite-Mega"), "leaving cures it")
s = match(H, P, "Hippowdon", "Flamethrower / Yawn / 100 78 / me mega"); r = only(s, "attack", "Earthquake"); s.S["st_me"] = {}; q = only(s, "attack", "Earthquake"); ok(r["Flamethrower"] < q["Flamethrower"] - .03, "staying while drowsy costs something")
# --- Encore: three moves of the target, and a second one fails while it lasts
E = "Latias,Heatran,Mawile,Hippowdon,Archaludon,Mimikyu"; Q = "Primarina,Cinderace,Dragonite-Mega"
s = match(E, Q, "Latias", "Encore / Recover / 88 100 / first opp"); ok(s.S["enc_foe"] == ("Recover", 3), "it had moved: three more turns"); x = advice(s); ok("Encore" not in x, f"not twice in a row {x}")
s.say("Encore / Recover / 88 100 / first opp"); ok(s.S["enc_foe"] == ("Recover", 2), "a second Encore does not make it longer")
s.say("Moonblast / Recover / 88 90"); s.say("Moonblast / Recover / 88 90"); ok(s.S["enc_foe"] is None and "Encore" in advice(s), "over: it is an option again")
s = match(E, Q, "Latias", "Moonblast / Recover / 88 90", "Encore / Recover / 88 100 / first me"); ok(s.S["enc_foe"] == ("Recover", 2), "it had not moved yet: two more turns")
s.say("Moonblast / switch Mawile / 88 60"); ok(s.S["enc_foe"] is None, "leaving ends it")
# --- abilities
s = match(O, "Primarina,Cinderace,Dragonite-Mega", "Mimikyu", "- / Swords Dance / 100 90"); ok(s._foe(s.S).ability == "Disguise", "chip damage does not break it"); s.say("Sparkling Aria / Swords Dance / 100 78"); ok(s._foe(s.S).ability == X.BUSTED, "a hit does")
s = match(O, P, "Archaludon", "Draco Meteor / Draco Meteor / 19 1 / me mega, first me"); ok(s.S["ab_foe"].get("Archaludon") == "Sturdy", "1% left: Sturdy")
s = match("Baxcalibur,Corviknight,Garchomp,Metagross,Hatterene,Heatran", "Cinderace,Primarina,Dragonite-Mega", "Corviknight", "Pyro Ball / switch Baxcalibur / 100 70"); ok(s.S["b_foe"].get("atk") == 1, "Thermal Exchange")
# --- numbers
b = foe_mon("Basculegion"); pr = s.sets if hasattr(s, "sets") else next(m for m in load_team() if m.name == "Primarina"); ok(damage(b, pr, "Last Respects", boosts={"fallen": 1}) > 1.8 * damage(b, pr, "Last Respects"), "Last Respects grows"); ok(damage(b, pr, "Hex", boosts={"d_ill": 1}) > 1.8 * damage(b, pr, "Hex"), "Hex on a status")
ok((X.awake("slp", 0), X.awake("slp", 2)) == (0., 1.), "one or two turns")
# --- the roll decides: a KO on half of the rolls is worth less than a sure one and more than none
s = match(B, "Cinderace,Primarina,Dragonite-Mega", "Metagross", "- / Protect / 100 100"); V = []
for h in (.60, .93, 1.): s.S["foe"]["Metagross"]["hp"] = h; V.append(only(s, "attack", "Psychic Fangs")["Pyro Ball"])
ok(V[0] > V[2], f"value falls with their HP {V}")
s = match(H, "Primarina,Cinderace,Dragonite-Mega", "Hippowdon", "Sparkling Aria / Slack Off / 100 3"); ok(any(t.startswith("Sure KO") and "Aqua Jet" in t for t in s.warnings()), "a sure KO is marked")
for bad in ("Moonblast / Earthquake / 50 50 / me missedd", "Moonblast / Earthquake / 50 50 / crit"):
    try: s.say(bad)
    except ValueError: continue
    raise SystemExit(f"FAILED accepted: {bad}")
shutil.rmtree(tmp); print("seen ok")
