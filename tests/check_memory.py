"""Memory of the match, switches that must not vanish, Haze and Encore, and the look-ahead, in Singles.
python tests/check_memory.py"""
import os, pathlib, shutil, sys, tempfile
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp())
for f in ("stats.json", "battle_model.json", "seen_items.json"): shutil.copy(root / "data" / f, tmp)
shutil.copy(root / "tests" / "team_singles.json", tmp / "team.json"); os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="singles")
from champs.live import *
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {s.d['picks'][0]} / {lines[0]}", *lines[1:]]; s.run(); return s
sw = lambda s: sum(p for (k, _), p in decide(s.S, s.md)[1].items() if k == "switch")
O = "Slowbro,Arcanine,Gliscor,Toxapex,Dragalge,Corviknight"; P = "Dragonite-Mega,Meowscarada,Cinderace"
# --- a real match: the first turn, with five unknown Pokemon behind it
for lead in ("Slowbro", "Gliscor", "Toxapex"): s = match(O, P, lead); ok(sw(s) > .01, f"{lead} can switch on turn 1: {sw(s):.3f}")
s = match(O, P, "Slowbro", "Thunderbolt / switch Gliscor / 100 100", "Haze / switch Slowbro / 100 100"); pr = decide(s.S, s.md)[1]; q = {w: p for (k, w), p in pr.items() if k == "switch"}
ok(max(q, key=q.get) == "Gliscor", f"immune to Thunderbolt and already seen: it comes in {q}")
# --- what they did against this same Pokemon of ours counts
a = match(O, P, "Slowbro", "Thunderbolt / Scald / 90 90", "Thunderbolt / Scald / 80 80", "Thunderbolt / Scald / 70 70")
b = match(O, P, "Slowbro", "Thunderbolt / switch Gliscor / 100 100", "Thunderbolt / switch Slowbro / 90 80", "Thunderbolt / switch Gliscor / 80 100", "Thunderbolt / switch Slowbro / 70 70"); ok(sw(b) > sw(a) + .05, f"it kept leaving: {sw(a):.2f} {sw(b):.2f}")
ok(list(b.S["log"].face.values()) and b.S["log"].turn == 4 and "Thunderbolt" in b.S["my_rev"]["Dragonite-Mega"], "the match is remembered"); n = list(b.S["log"]); b.say("Thunderbolt / Scald / 60 50"); b.undo(); ok(list(b.S["log"]) == n, "undo")
# --- Haze and Encore
s = match(O, P, "Corviknight", "Draco Meteor / Iron Defense / 100 70"); ok(s.S["b_foe"].get("def") == 2 and s.S["b_me"].get("spa") == -2, "boosts"); s.say("Haze / Roost / 100 100"); ok(not any(s.S["b_foe"].values()) and not any(s.S["b_me"].values()), "Haze clears both sides")
s = match(O, P, "Corviknight", "Haze / Iron Defense / 100 100 / first me"); ok(s.S["b_foe"] == {"def": 2}, "a boost after Haze stays")
E = "Primarina,Cinderace,Meowscarada"; s = match(O, E, "Corviknight", "Moonblast / Roost / 100 80", "Encore / Roost / 100 80 / first me"); ok(s.S["enc_foe"][0] == "Roost", "Encore locks the last move")
ok({w for k, w in decide(s.S, s.md)[1] if k != "switch"} == {"Roost"}, "it repeats it or leaves"); t = match(O, E, "Corviknight", "Moonblast / Roost / 100 80", "Encore / Roost / 100 80 / first me, opp enc none"); ok(t.S["enc_foe"] is None, "correction")
s.say("Moonblast / switch Toxapex / 100 60"); ok(s.S["enc_foe"] is None, "a switch ends it")
# --- old models without memory still work
m = json.loads((tmp / "battle_model.json").read_text()); m.pop("W"); m.pop("ws"); (tmp / "battle_model.json").write_text(json.dumps(m)); s = match(O, P, "Slowbro", "Thunderbolt / Scald / 90 90"); ok(s.md.W is None and decide(s.S, s.md)[0], "model without memory")
shutil.rmtree(tmp); print("memory ok")
