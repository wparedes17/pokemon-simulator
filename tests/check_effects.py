"""Poison, side effects, weather, Libero, hazards and stall play in Singles, on the matches that showed the problems.
python tests/check_effects.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
for f in ("stats.json", "battle_model.json"): shutil.copy(root / "data" / f, tmp)
shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
from champs.engine import damage, duel
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
T = {m.name: m for m in load_team()}; M = lambda n, *a, **k: foe_mon(n)
# --- poison in the 1v1 simulation
from champs.sets import load_pool
a, b = T["Primarina"], foe_mon("Snorlax"); foes = [m for m in load_pool(40) if m.ability != "Poison Heal"]
d = lambda **k: float(np.mean([duel(x, y, .8, .8, fresh=False, **k) for x in T.values() for y in foes]))      # an average: poison can switch on Torrent and the like
ok(d(sy="psn") > d() + .02 and d(sx="psn") < d() - .02, "poison helps whoever is not poisoned"); ok(d(sx="tox", nx=5) < d(sx="tox"), "bad poison grows")
g = foe_mon("Gliscor"); ok(g.ability == "Poison Heal" and duel(a, g, .8, .8, fresh=False, sy="psn") <= duel(a, g, .8, .8, fresh=False), "Poison Heal is not hurt by poison")
ok([round(16 * X.residual(b, "tox", n, None) + 1) for n in (0, 1, 2)] == [1, 2, 3] and X.residual(a, "psn", 0, None) == 1 / 8, "poison damage per turn")
# --- the Glimmora / Gliscor match
STALL_ = "Snorlax,Gliscor,Mimikyu,Whimsicott,Sinistcha,Glimmora"; P = "Golisopod-Mega,Meowscarada,Primarina"
L = ["Glimmora", "Iron Head / Toxic Spikes / 100 1 / me mega", "Sucker Punch / Toxic / 100 1", "Sucker Punch / Toxic Spikes / 100 1", "Leech Life / Spikes / 82.8 0", "in / - / Gliscor", "Leech Life / Protect / 66.2 100", "Leech Life / Substitute / 0 75", "in / Primarina / -"]
s = match(STALL_, P, *L[:2]); ok(s.S["tspikes_me"] == 2, "Toxic Debris + Toxic Spikes = 2 layers")
s = match(STALL_, P, *L[:4]); r = decide(s.S, s.md); ok(r[0][0][2] != "Sucker Punch", f"no Sucker Punch into a status streak: {r[0]}"); ok(not s.S["st_me"].get("Golisopod-Mega"), "Steel types cannot be poisoned"); ok(any("STALL" in t for t in s.warnings()), "stall plan spotted")
s = match(STALL_, P, *L); S = s.S; ok((S["spikes_me"], S["tspikes_me"], S["st_me"]["Primarina"], S["sub_foe"]) == (1, 2, "tox", True), "hazards, poison on entry, Substitute"); res = decide(S, s.md)[0]
ok(res[0][2] == "Sparkling Aria", f"sound move through the Substitute: {res[0]}"); s.say("Sparkling Aria / Protect / 90 81"); ok(s.S["tox_me"] == 1 and s.S["prot_foe"] and s.S["sub_foe"], "poison counter, Protect keeps the Substitute")
s.say("Sparkling Aria / Earthquake / 40 20 / me ok, tspikes me 0, wx rain, sub opp off"); ok((s.S["st_me"]["Primarina"], s.S["tspikes_me"], s.S["wx"], s.S["sub_foe"]) == ("", 0, "Rain", False), "corrections")
# --- the Charizard match
C = ["Dragapult", "Draco Meteor / Draco Meteor / 34.7 0 / me mega", "in / - / Charizard", "- / Dragon Pulse / 0 100 / opp mega", "in / Cinderace / -"]; O = "Golisopod,Charizard,Kingambit,Archaludon,Blaziken,Dragapult"; Q = "Dragonite-Mega,Cinderace,Mimikyu"
s = match(O, Q, *C); ok(s.S["wx"] == "Sun", "Drought"); s.say("Gunk Shot / Roost / 100 54"); S = s.S; ok(S["ty_me"] == "Poison" and S["wxt"] == 3, "Libero type, Sun turns")
z = foe_mon("Charizard-Mega-Y"); c = T["Cinderace"]; hit = lambda m, w: damage(z, m, "Flamethrower", w) / c.stats["hp"]; ok(hit(c, "Sun") < 1 < hit(X.retyped(c, "Poison"), "Sun") and hit(X.retyped(c, "Poison"), None) < 1, "the KO needed Libero and Sun together")
s.say("- / Flamethrower / 0 54"); s.say("in / Mimikyu / -"); ok(s.S["ty_me"] is None and s.S["wx"] == "Sun", "type resets, Sun stays"); s.say("Swords Dance / switch Kingambit / 100 100"); ok(s.S["wx"] == "Sun", "Sun stays after Charizard leaves"); s.say("Shadow Claw / - / 90 60"); ok(s.S["wx"] is None, "Sun ends after 5 turns")
# --- side effects of attacks are worth something, but not against those who cannot be poisoned
s = match("Snorlax,Gliscor,Mimikyu,Whimsicott,Sinistcha,Glimmora", "Cinderace,Meowscarada,Primarina", "Snorlax"); val = lambda: next(v for v, k, w in decide(s.S, s.md)[0] if w == "Gunk Shot")
v = val(); old = X.STATUS_CHANCE.pop("gunkshot"); w = val(); X.STATUS_CHANCE["gunkshot"] = old; ok(v > w, f"Gunk Shot's poison counts ({w:+.3f} -> {v:+.3f})")
ok(X.immune("psn", foe_mon("Kingambit")) and X.immune("psn", foe_mon("Glimmora")) and X.immune("brn", c) and not X.immune("psn", c), "immunities")
s = match(O, "Primarina,Cinderace,Mimikyu", "Kingambit", "Moonblast / Toxic / 87.5 50"); ok(s.S["st_me"]["Primarina"] == "tox", "Toxic is noted by itself"); s = match(O, "Primarina,Cinderace,Mimikyu", "Kingambit", "Moonblast / Toxic / 100 50 / me ok"); ok(not s.S["st_me"]["Primarina"], "and can be corrected")
shutil.rmtree(tmp); print("effects ok")
