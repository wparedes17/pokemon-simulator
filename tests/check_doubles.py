"""Doubles: Fake Out, Mega or not, Tailwind twice, Perish Song, Shadow Tag, items, Speed doubts.   python tests/check_doubles.py"""
import os, pathlib, shutil, sys, tempfile, time
root = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(root)); tmp = pathlib.Path(tempfile.mkdtemp()); (tmp / "doubles").mkdir()
for f in ("stats.json", "battle_model.json"):
    if (root / "data" / "doubles" / f).exists(): shutil.copy(root / "data" / "doubles" / f, tmp / "doubles" / f)
from json import dumps
M = lambda n, i, a, m, s: dict(name=n, item=i, ability=a, moves=m.split(","), spread=s)
(tmp / "doubles" / "team.json").write_text(dumps([M("Dragonite-Mega", "Dragoninite", "Multiscale", "Dragon Pulse,Protect,Tailwind,Heat Wave", "Modest:2/0/0/32/0/32"), M("Gholdengo", "Life Orb", "Good as Gold", "Make It Rain,Shadow Ball,Protect,Nasty Plot", "Modest:2/0/0/32/0/32"),
    M("Raichu-Mega-Y", "Raichunite Y", "No Guard", "Zap Cannon,Focus Blast,Protect,Fake Out", "Hasty:0/2/0/32/0/32"), M("Primarina", "Leftovers", "Liquid Voice", "Protect,Hyper Voice,Moonblast,Calm Mind", "Modest:22/0/24/4/0/16"),
    M("Arcanine-Hisui", "Focus Sash", "Rock Head", "Flare Blitz,Protect,Head Smash,Extreme Speed", "Jolly:2/32/0/0/0/32"), M("Rillaboom", "Miracle Seed", "Grassy Surge", "Fake Out,Grassy Glide,Wood Hammer,High Horsepower", "Adamant:24/32/1/0/1/8")]))
os.environ.update(CHAMPS_DATA=str(tmp), CHAMPS_FORMAT="doubles")
from champs.doubles_live import *; from champs.doubles import *; import champs.doubles as E
def ok(c, what):
    if not c: raise SystemExit(f"FAILED {what}")
def match(opp, picks, *lines): s = Session(opp.split(",")); s.d["picks"] = picks.split(","); s.d["lines"] = [f"start / {', '.join(s.d['picks'][:2])} / {lines[0]}", *lines[1:]]; s.run(); return s
mv = lambda n, t=None: ("move", n, t)
def adv(s, *foe): S, _ = s.state(); return decide(S, [{a: 1.} if a else {} for a in foe], mega=not s._evolved()), S
O = "Incineroar,Whimsicott,Gengar,Rillaboom,Milotic,Metagross"; P = "Dragonite,Primarina,Gholdengo,Rillaboom"
# --- Fake Out: Inner Focus is there until it Mega Evolves
s = match(O, P, "Incineroar, Whimsicott"); S, _ = s.state(); fo = [[mv("Tailwind"), mv("Protect")], [mv("Fake Out", 0), mv("Protect")]]
ok(resolve(S, fo)[0].tw[0] == 0, "Mega Dragonite flinches"); T = resolve(S, fo, hold={(0, 0)})[0]; ok(T.tw[0] == 3, "normal Dragonite does not"); ok(T.act[0][0].name == "Dragonite-Mega" and not T.act[0][0].evo and not T.act[0][0].full, "and it can still evolve later")
r, S = adv(s, mv("Fake Out", 0), mv("Protect")); v = {(o, m): x for x, o, m in r}; best = r[0]; ok(best[2] is None or best[1][0][1] == "Protect" or best[1][0][0] == "switch", f"expecting Fake Out it does not evolve: {best}")
r, S = adv(s, mv("Flare Blitz", 1), mv("Protect")); ok(next(m for _, o, m in r if o[0][0] == "move") == 0, "without Fake Out it does")
s = match("Lopunny,Whimsicott,Gengar,Rillaboom,Milotic,Metagross", "Primarina,Rillaboom,Gholdengo,Dragonite", "Lopunny, Metagross"); S, _ = s.state()      # the slower Fake Out comes too late
S.act[1][0].evo = True; T = resolve(S, [[mv("Protect"), mv("Fake Out", 1)], [mv("Fake Out", 1), mv("Iron Head", 1)]])[0]; ok(T.act[1][1].hp == 1., "our Fake Out is stopped by a faster one")
# --- it expects Fake Out from who just came in, and only then
s = match(O, P, "Incineroar, Whimsicott"); d = s.advice_data()[1][0]; q = sum(p for a, p in d.items() if a[1] == "Fake Out")
if s.md.en: ok(q > .35, f"Incineroar leads: Fake Out {q:.2f}"); ok(any("Fake Out" in t for t in s.warnings(*reversed(s.advice_data()[1:]))), "and the page says so")
s.say("Dragon Pulse>1 / Protect / Fake Out>1 / Tailwind / 95 100 60 100 / nomega1"); ok(not any(a[1] == "Fake Out" for a in s.advice_data()[1][0]), "not on the second turn")
# --- Tailwind does not work twice
s = match(O, P, "Milotic, Metagross", "Tailwind / Protect / Protect / Protect / 100 100 100 100"); S, _ = s.state(); ok(S.tw[0] == 3, "three turns left"); ok(not any(a and a[1] == "Tailwind" for a in legal(S, 0, 0)), "not offered again"); ok(resolve(S, [[mv("Tailwind"), None], [None, None]])[0].tw[0] == 2, "and it would not last longer")
# --- Perish Song and Shadow Tag
s = match(O, P, "Gengar, Milotic", "Heat Wave / Protect / Perish Song / Protect / 100 100 80 100 / mega1"); S, _ = s.state(); ok([u.perish for x in S.act for u in x] == [3] * 4, "three turns to live"); ok(not any(a[0] == "switch" for a in legal(S, 0, 1)), "Mega Gengar: trapped")
ok(any("Perish" in t and "trapped" in t for t in s.warnings(S, s.advice_data()[1])), "said on the page")
s.say("Heat Wave / Protect / Protect / Protect / 100 100 80 100"); s.say("Dragon Pulse>1 / Protect / - / Protect / 100 100 0 100"); s.say("in / Metagross"); S, _ = s.state(); ok([u.perish for u in S.act[0]] == [1, 1] and S.act[1][0].perish == 0, "last turn; the newcomer is free")
r, S = adv(s, mv("Protect"), mv("Protect")); ok(all(a[0] == "switch" for a in r[0][1]), f"Gengar is gone: both leave {r[0]}"); s.say("sw Gholdengo / sw Rillaboom / Protect / Protect / 100 100 100 100"); s.say("sw Dragonite / Fake Out>2 / Protect / - / 100 100 100 95"); S, _ = s.state(); ok(S.act[0][0].perish == 0, "leaving cures it")
S = start([s.byp[n] for n in ("Gholdengo", "Primarina", "Dragonite", "Rillaboom")], [foe_mon_("Gengar-Mega") for foe_mon_ in [lambda n: DM.foe_mon(n)]] + [DM.foe_mon("Milotic"), DM.foe_mon("Metagross"), DM.foe_mon("Rillaboom")]); S.act[1][0].evo = True; ok(any(a[0] == "switch" for a in legal(S, 0, 0)) and not any(a[0] == "switch" for a in legal(S, 0, 1)), "Ghosts are never trapped")
S = start([s.byp[n] for n in ("Dragonite", "Primarina", "Gholdengo", "Rillaboom")], [DM.foe_mon(n) for n in ("Gengar-Mega", "Incineroar", "Metagross", "Milotic")]); T = resolve(S, [[mv("Protect"), mv("Protect")], [mv("Perish Song"), mv("Parting Shot", 0)]])[0]; evaluate(T)
T = resolve(S, [[mv("Tailwind"), mv("Calm Mind")], [mv("Perish Song"), mv("Parting Shot", 1)]])[0]; ok(all(not u.perish for x in T.bench for u in x) and T.act[0][0].perish == 3, "Parting Shot after Perish Song: who leaves is free"); evaluate(T)
# --- items
s = match(O, P, "Incineroar, Milotic", "Dragon Pulse>1 / Protect / - / Protect / 100 100 60 100 / opp1 ate, opp2 item Life Orb"); S, _ = s.state(); ok(S.act[1][0].mon.item == "" and S.act[1][1].mon.item == "Life Orb", "berry gone, Life Orb seen"); s.say("sw Gholdengo / Protect / sw Metagross / Protect / 100 100 100 100"); S, _ = s.state(); ok(next(u for u in S.bench[1] if u.name.startswith("Incineroar")).mon.item == "", "also on the bench")
s = match(O, P, "Incineroar, Milotic", "Dragon Pulse>1 / Protect / - / Protect / 100 100 60 100 / opp1 item Sitrus Berry"); S, _ = s.state(); ok(S.act[1][0].mon.item == "Sitrus Berry", "told"); s.say("Dragon Pulse>1 / Protect / - / Protect / 100 100 40 100"); S, _ = s.state(); ok(S.act[1][0].mon.item == "", "at 40% it has eaten it")
for bad in ("opp1 item Foo", "opp1 atee"):
    try: s.say(f"Dragon Pulse>1 / Protect / - / Protect / 100 100 40 100 / {bad}")
    except ValueError: continue
    raise SystemExit(f"FAILED accepted: {bad}")
# --- `ok` remembers that it did not evolve
s = match(O, P, "Incineroar, Whimsicott"); old = s.md.predict; ok_ = Session.advice_data
def fixed(self): r, d, S = ok_(self); o = (mv("Tailwind"), mv("Protect")); return [(1., o, None)], d, S
Session.advice_data = fixed; s.say("ok / Fake Out>1 / - / 95 100 100 100"); Session.advice_data = ok_; ok("nomega1" in s.d["lines"][-1] and not s._evolved() and s.v["s"][0]["tw"] == 3, f"{s.d['lines'][-1]}")
# --- a small Speed gap is a doubt, a large one is not
S, _ = s.state(); a = spd(S, S.act[1][0], 1); S.slack = .9; ok(abs(spd(S, S.act[1][0], 1) / a - .9) < 1e-9, "slack")
# --- the last Pokemon does not hide behind Protect when that changes nothing
S = State(); S.act = [[U(s.byp["Gholdengo"]), None], [U(DM.foe_mon("Incineroar"), .3), None]]; r = decide(S, [{mv("Flare Blitz", 0): 1.}, {}]); ok(r[0][1][0][1] != "Protect", f"{r[:3]}")
s = match(O, P, "Incineroar, Rillaboom"); t = time.time(); s.advice_data(); t = time.time() - t; ok(t < 6, f"{t:.1f} s for one decision")
# --- two turns: the order is still best first, nothing is lost, and it copes with a last Pokemon and with the end of the battle
S, p = s.state(); d = s.advice_data()[1]; one, two = decide(S, d), decide(S, d, model=DM.follow(s.md, S, p)); ok([v for v, *_ in two] == sorted((v for v, *_ in two), reverse=True), "sorted"); ok(sorted(map(repr, [x[1:] for x in one])) == sorted(map(repr, [x[1:] for x in two])), "same choices")
S = State(); S.act = [[U(s.byp["Gholdengo"]), None], [U(DM.foe_mon("Incineroar"), .05), None]]; r = decide(S, s.md.predict(S, {}, ["entry"] * 2), model=DM.follow(s.md, S, {})); ok(r[0][1][0][1] in ("Make It Rain", "Shadow Ball"), f"it takes the win: {r[:2]}")
shutil.rmtree(tmp); print(f"doubles ok ({1000 * t:.0f} ms for a first turn)")
