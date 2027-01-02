"""Live Doubles match. Same idea as live.py: a list of typed lines, state rebuilt from it, everything updated at the end."""
import json, re, time, difflib
from .dex import DATA, MOVES, ITEMS, SPECIES, tid, species
from .live import plain, foe_form, effects
from .team_builder import load_team
from . import battle_model as B
from .updater import importance
from .doubles import PROTECT, resolve, enter, on_field, decide, best_in, plain_form, trapped
from . import doubles_model as DM
from .doubles_team import choose_four

HELP = """Each turn, in this order (left Pokemon first):
   our left / our right / their left / their right / HP HP HP HP  [/ extras]
   ok / moonblast>1 / protect / 80 100 45 0
ok             we did what the tool said (replaces both of our actions)
moon           the start of a move name is enough
>1 or >2       their target: our left or our right (optional, improves learning)
sw primarina   switch         parting shot + sneasler    pivot: who came in after the move
sw golisopod + heatran         it came in, was hit and left again (Emergency Exit)
-              did not act, or the slot is empty
HP             4 numbers in %, at the END of the turn: our left, our right, their left, their right. 0 = fainted or empty
Extras, separated by commas:
   mega1 | mega2                     their left / right Mega Evolved this turn
   nomega1 | nomega2                 our left / right could Mega Evolve but did NOT
   memega1 | memega2                 ours Mega Evolved but then could not act (flinched, fainted)
   opp1 brn, me2 par, opp2 ok        status (brn par tox slp, ok = cured)
   opp1 atk+2, me2 spe-1             only for changes the tool does not show
   opp1 ate, me2 ate                 it ate its berry (or used up its item)
   opp2 item Life Orb | none         the item the game showed
   wx rain | wx none, terr grassy | terr none, tr on | tr off, tw me on | tw opp off
Open team list visible?   sheet Sneasler: Close Combat, Dire Claw, Fake Out, Protect @ White Herb
Commands: undo, state, help, win, loss, quit (keeps the match)"""

class Session:
    def __init__(self, opp=None):
        self.f = DATA / "live.json"; self.team = load_team(); self.byp = {plain(m.name): m for m in self.team}
        self.d = dict(opp=[plain(species(o)["name"]) for o in opp], picks=None, lines=[], start=int(time.time())) if opp else json.loads(self.f.read_text(encoding="utf-8")); self.v = None; self.obs = []; self.need = []
    def save(self): self.f.write_text(json.dumps(self.d), encoding="utf-8")
    def _find(self, n, pool, what):
        k = tid(n); c = [x for x in pool if tid(x) == k] or [x for x in pool if tid(x) in SPECIES and k in SPECIES and species(x)["base"] == species(n)["base"]] or [x for x in pool if tid(x).startswith(k)] if k else []
        if len(c) != 1: raise ValueError(f"'{n.strip()}' {'is ambiguous' if c else 'is not'} in {what}: {', '.join(c or pool)}")
        return c[0]
    def ours(self, n): return self._find(n, self.d["picks"] or list(self.byp), "our picks" if self.d["picks"] else "our team")
    def theirs(self, n): return self._find(n, self.d["opp"], "their team")
    # ---- replay of typed lines
    def run(self):
        self.md = DM.load(); self.v = None; self.obs = []; self.need = []; self.sheet = {}; self.best = None
        for i, ln in enumerate(self.d["lines"]): self._apply(ln)
    def say(self, ln):
        if self.v and not self.need and re.match(r"\s*ok\s*/", ln.lower()):          # store what `ok` meant, so replays never change
            res, _, S = self.advice_data(); a, m = res[0][1:]; ln = " / ".join(self._txt(x) for x in a) + ln.strip()[2:]; ext = ln.lower().split("/")[5:]; can = [sl for sl in self.may_evolve(S) if a[sl] and a[sl][0] == "move"]
            no = [f"nomega{sl + 1}" for sl in can if sl != m and (m is None or sl < m)]
            if no and not any("nomega" in e for e in ext): ln += (", " if ext else " / ") + ", ".join(no)
        self.d["lines"].append(ln)
        try: self.run()
        except (ValueError, KeyError, IndexError, StopIteration) as e: self.d["lines"].pop(); self.run(); raise ValueError(str(e).strip("\"'"))
        self.save()
    def undo(self):
        if self.d["lines"]: self.d["lines"].pop()
        self.run(); self.save()
    @staticmethod
    def _txt(a): return "-" if a is None else f"sw {plain(a[1])}" if a[0] == "switch" else a[1] + (f">{'ally' if a[2] == 2 else a[2] + 1}" if a[2] is not None else "")
    def state(self):
        m = self.v["s"][0]["mons"]; gone = self._evolved()                     # one Mega Evolution per match: after it the other one stays as it is
        return DM.build(self.v, 0, {n: plain_form(self.byp[n]) if gone and self.byp[n].mega and not (n in m and m[n]["evo"]) else self.byp[n] for n in self.d["picks"]})
    def _new(self, n): return dict(name=n, hp=1., st="", b={}, rev=[], last=None, prev="entry", entry=True, new=False, prot=False, pnow=False, used=False, mega=False if self.megaused else None, lock=0, taunt=0, evo=False, item=None, perish=0)
    def _sync(self, S):
        """State -> stored view"""
        v = self.v; v["wx"], v["wxt"], v["ter"], v["tert"], v["tr"] = S.wx, S.wxt, S.ter, S.tert, S.tr
        for i in (0, 1):
            x = v["s"][i]; x["tw"], x["scr"] = S.tw[i], dict(S.scr[i])
            for u in [u for u in S.act[i] if u] + S.bench[i]:
                m = x["mons"].get(plain(u.name))
                if m: m.update(b={k: q for k, q in u.b.items() if q}, st=u.st, last=u.last, entry=u.entered, prot=u.prot, lock=u.lock, taunt=u.taunt, evo=u.evo, used=m["used"] or u.used, perish=u.perish)
    def _enter(self, S, side, sl, n):
        x = self.v["s"][side]
        if n in x["act"]: raise ValueError(f"{n} is already on the field")
        if n in x["mons"] and x["mons"][n]["hp"] <= 0: raise ValueError(f"{n} has already fainted")
        if n not in x["mons"] and len(x["mons"]) >= 4: raise ValueError(f"They already showed 4 Pokemon: {', '.join(x['mons'])}")
        x["mons"].setdefault(n, self._new(n)); u = next((u for u in S.bench[side] if plain(u.name) == n), None)
        if u is None: S2, _ = self.state(); u = next(u for u in S2.bench[side] if plain(u.name) == n)
        else: S.bench[side].remove(u)
        old = S.act[side][sl]
        if old and old.hp > 0: old.b, old.perish = {}, 0; S.bench[side].append(old)
        enter(S, side, sl, u); x["act"][sl] = n; x["mons"][n]["prev"] = "entry"
    def _move(self, t, name, side, mon):
        """resolve an abbreviated move"""
        k = tid(t); pool = list(mon.moves) if side == 0 else list(self.sheet[name]["moves"]) if name in self.sheet else list(B.profile(mon.name)[1])
        for c in ([m for m in pool if tid(m) == k], [m for m in pool if tid(m).startswith(k)][:1 if side else 9]):
            if len(c) == 1: return c[0]
            if len(c) > 1: raise ValueError(f"'{t}' is ambiguous: {', '.join(c)}")
        if side == 0: raise ValueError(f"{mon.name} does not have '{t}': {', '.join(pool)}")
        if k in MOVES: return MOVES[k]["name"]
        c = [m["name"] for q, m in MOVES.items() if q.startswith(k)] if len(k) > 3 else []
        if len(c) == 1: return c[0]
        raise ValueError(f"Unknown move '{t}'. Close: {', '.join(c[:4] or [MOVES[q]['name'] for q in difflib.get_close_matches(k, MOVES, 3)])}")
    def _action(self, t, side, sl, S):
        """typed action -> (engine action or None, pivot name or None)"""
        n = self.v["s"][side]["act"][sl]; u = S.act[side][sl]; t = t.strip()
        if t in ("-", ""): return None, None
        q = re.match(r"-\s*\+\s*(.+)", t)                                      # "- + name": forced out before it could act
        if q: return None, (self.ours if side == 0 else self.theirs)(q[1])
        if not u or u.hp <= 0: raise ValueError(f"{'Our' if side == 0 else 'Their'} {'left' if sl == 0 else 'right'} slot is empty: use '-'")
        q = re.match(r"(?:sw|switch)[ :]+(.+)", t, re.I)
        if q: who = self.ours if side == 0 else self.theirs; p, _, piv = q[1].partition("+"); return ("switch", who(p.strip()), None), who(piv.strip()) if piv.strip() else None      # "sw golisopod + heatran": it came in, was hit and left again
        t, _, piv = t.partition("+"); mv, _, tg = t.partition(">"); mv = self._move(mv, n, side, u.mon); tg = tg.strip().lower()
        if tg and tg not in ("1", "2", "ally", "l", "r"): raise ValueError(f"Target must be >1 (left) or >2 (right), not '{tg}'")
        return ("move", mv, {"1": 0, "l": 0, "2": 1, "r": 1, "ally": 2}.get(tg)), ((self.ours if side == 0 else self.theirs)(piv) if piv.strip() else None)
    def _apply(self, ln):
        low = ln.strip().lower()
        if low.startswith("sheet "):
            n, _, r = ln.strip()[6:].partition(":"); n = self.theirs(n); mv, _, it = r.partition("@"); ms = []
            for m in mv.split(","):
                if tid(m) not in MOVES: raise ValueError(f"Unknown move '{m.strip()}'")
                ms.append(MOVES[tid(m)]["name"])
            form = foe_form(n, None); p = B.profile(form)[0]; it = it.strip()
            if it and tid(it) not in ITEMS: raise ValueError(f"Unknown item '{it}'")
            self.sheet[n] = dict(moves=ms, item=ITEMS[tid(it)]["name"] if it else p.item, ability=p.ability)
            if self.v: self.v["s"][1]["sheet"] = self.sheet
            return
        q = [x.strip() for x in ln.split("/")]
        if self.v is None:                                                     # leads: "start / A, B / C, D"
            a = [self.ours(x) for x in q[1].split(",")]; b = [self.theirs(x) for x in q[2].split(",")]
            if len(set(a)) != 2 or len(set(b)) != 2: raise ValueError("Two leads each, separated by a comma")
            self.megaused = False; side = lambda p, act: dict(act=list(act), mons={n: self._new(n) for n in act}, preview=p, tw=0, scr={}, dead=0, sheet={})
            self.v = dict(s=[side(self.d["picks"], a), side(self.d["opp"], b)], wx=None, wxt=0, ter=None, tert=0, tr=0); self.v["s"][1]["sheet"] = self.sheet; S, _ = self.state()
            for sd, sl, u in sorted([(i, j, S.act[i][j]) for i in (0, 1) for j in (0, 1)], key=lambda z: -z[2].mon.stats["spe"]): k = dict(u.b); enter(S, sd, sl, u); u.b = {**k, **u.b}
            self._sync(S); return
        if self.need:
            ns = [x.strip() for x in re.split(r"[,/]", q[0] == "in" and "/".join(q[1:]) or ln) if x.strip()]
            if len(ns) != len(self.need): raise ValueError(f"I need {len(self.need)} name(s), in this order: {self._need_txt()}")
            S, _ = self.state()
            for (sd, sl), n in zip(self.need, ns): self._enter(S, sd, sl, (self.ours if sd == 0 else self.theirs)(n))
            self._sync(S); self.need = []; return
        if len(q) < 5: raise ValueError("Use: our left / our right / their left / their right / 4 HP values   (or: ok / their left / their right / 4 HP values)")
        hp = [float(x.rstrip("%")) / 100 for x in q[4].replace(",", " ").split()]; ext = [e.strip().lower() for e in ",".join(q[5:]).split(",") if e.strip()]
        if len(hp) != 4 or not all(0 <= h <= 1 for h in hp): raise ValueError("Give four HP numbers from 0 to 100: ours left, ours right, theirs left, theirs right")
        v = self.v; opp = v["s"][1]
        for sl in (0, 1):                                                      # Mega bookkeeping first: it decides which form acted
            n = opp["act"][sl]
            if f"mega{sl + 1}" in ext:
                if not n or opp["mons"][n]["hp"] <= 0: raise ValueError(f"mega{sl + 1}: that slot is empty")
                opp["mons"][n]["mega"] = True; self.megaused = True
        for sl in (0, 1):
            n = opp["act"][sl]; t = q[2 + sl].lower()
            if n and opp["mons"][n]["mega"] is None and t not in ("-", "") and not re.match(r"sw(itch)?[ :]", t): opp["mons"][n]["mega"] = False
        if self.megaused:
            for m in opp["mons"].values():
                if m["mega"] is None: m["mega"] = False
        S, pres = self.state(); acts = [[None, None], [None, None]]; piv = {}
        for i in range(4):
            sd, sl = divmod(i, 2); acts[sd][sl], p = self._action(q[i], sd, sl, S)
            if p: piv[(sd, sl)] = p
        for sl in (0, 1):                                                      # learn from what they did, using the state before the turn
            a = acts[1][sl]
            if not a: continue
            n = opp["act"][sl]; m = opp["mons"][n]; cat = "switch" if a[0] == "switch" else "protect" if tid(a[1]) in PROTECT else "status" if MOVES[tid(a[1])]["cat"] == "Status" else "attack"
            f = DM.features(S, sl, m["prev"], pres, self.sheet[n]["moves"] if n in self.sheet else m["rev"]); self.obs.append(dict(st=f["st"], actor=f["actor"], cat=cat, what=a[1], entered=f["entered"], w=importance(self.d.get("score")))); self.md.add(f, cat, a[1], self.obs[-1]["w"]); m["prev"] = cat
            if cat != "switch" and a[1] not in m["rev"]: m["rev"] = sorted(set(m["rev"]) | {a[1]})
        for sd in (0, 1):                                                      # switches: make sure the newcomer exists on both views
            for sl in (0, 1):
                a = acts[sd][sl]
                if a and a[0] == "switch":
                    x = v["s"][sd]
                    if a[1] in x["act"]: raise ValueError(f"{a[1]} is already on the field")
                    if a[1] in x["mons"] and x["mons"][a[1]]["hp"] <= 0: raise ValueError(f"{a[1]} has already fainted")
                    if a[1] not in x["mons"] and len(x["mons"]) >= 4: raise ValueError(f"They already showed 4 Pokemon: {', '.join(x['mons'])}")
                    x["mons"].setdefault(a[1], self._new(a[1])); u = next((u for u in S.bench[sd] if plain(u.name) == a[1]), None)
                    if u is None: raise ValueError(f"{a[1]} cannot come in")
                    acts[sd][sl] = ("switch", u.name, None)
        sw = {(sd, sl): plain(acts[sd][sl][1]) for sd in (0, 1) for sl in (0, 1) if acts[sd][sl] and acts[sd][sl][0] == "switch"}
        for sd, sl in ((0, 0), (0, 1), (1, 0), (1, 1)):                        # Mega Evolved but then flinched or fainted: its ability still triggers
            u = S.act[sd][sl]
            if f"{'mega' if sd else 'memega'}{sl + 1}" in ext and acts[sd][sl] is None and u and not u.evo:
                if sd == 0 and (self._evolved() or not u.mon.mega): raise ValueError(f"memega{sl + 1}: {plain(u.name)} cannot Mega Evolve")
                u.evo = True; on_field(S, sd, sl, u, u.mon.ability)
        hold = {(0, sl) for sl in (0, 1) if f"nomega{sl + 1}" in ext}
        if any(m["evo"] for m in v["s"][0]["mons"].values()): hold |= {(0, 0), (0, 1)}      # one Mega Evolution per match
        elif not hold and all(acts[0][sl] and acts[0][sl][0] == "move" and S.act[0][sl].mon.mega for sl in (0, 1)): hold = {(0, 1)}      # both could: the left one does, unless nomega1 is given
        S, _ = resolve(S, acts, book=True, hold=hold)
        for (sd, sl), n in sw.items(): v["s"][sd]["act"][sl] = n
        for (sd, sl), n in piv.items(): self._enter(S, sd, sl, n)
        self._sync(S)
        for i, m in enumerate(v["s"]):                                         # just came in: Fake Out works on its next turn
            for sl, n in enumerate(m["act"]):
                if n: m["mons"][n]["entry"] = (i, sl) in sw or (i, sl) in piv
        for e in ext:
            w = e.split(); r = re.fullmatch(r"(me|opp)([12])", w[0])
            if e in ("mega1", "mega2", "nomega1", "nomega2", "memega1", "memega2"): continue
            on = w[-1] != "off"
            if r and len(w) >= 2 and w[1] in ("ate", "item"):
                x = v["s"][0 if r[1] == "me" else 1]; n = x["act"][int(r[2]) - 1]; it = tid(" ".join(w[2:]))
                if not n: raise ValueError(f"'{e}': that slot is empty")
                if w[1] == "ate" and len(w) == 2 or it == "none": x["mons"][n].update(used=True, item="")
                elif w[1] == "item" and it in ITEMS: x["mons"][n].update(used=False, item=ITEMS[it]["name"])
                else: raise ValueError(f"Unknown item in '{e}'")
                continue
            if w[0] == "wx" and len(w) == 2 and w[1] in ("sun", "rain", "sand", "snow", "none"): v["wx"] = None if w[1] == "none" else w[1].capitalize(); v["wxt"] = 0 if w[1] == "none" else 4
            elif w[0] == "terr" and len(w) == 2 and w[1] in ("grassy", "psychic", "electric", "misty", "none"): v["ter"] = None if w[1] == "none" else w[1].capitalize(); v["tert"] = 0 if w[1] == "none" else 4
            elif w[0] == "tr" and len(w) == 2: v["tr"] = 4 if on else 0
            elif w[0] == "tw" and len(w) == 3: v["s"][0 if w[1] == "me" else 1]["tw"] = 3 if on else 0
            elif r and len(w) == 2:
                x = v["s"][0 if r[1] == "me" else 1]; n = x["act"][int(r[2]) - 1]; z = re.fullmatch(r"(atk|def|spa|spd|spe)([+-]\d)", w[1])
                if not n: raise ValueError(f"'{e}': that slot is empty")
                if w[1] in ("brn", "par", "tox", "psn", "slp", "frz", "ok"): x["mons"][n]["st"] = {"ok": "", "psn": "tox", "frz": "slp"}.get(w[1], w[1])
                elif z: b = x["mons"][n]["b"]; b[z[1]] = max(-6, min(6, b.get(z[1], 0) + int(z[2])))
                else: raise ValueError(f"I don't understand '{e}'")
            else: raise ValueError(f"I don't understand '{e}'")
        self.need = []
        for i, h in enumerate(hp):
            sd, sl = divmod(i, 2); x = v["s"][sd]; n = x["act"][sl]
            if not n:
                if h: raise ValueError(f"{'Our' if sd == 0 else 'Their'} {'left' if sl == 0 else 'right'} slot is empty: its HP must be 0")
                continue
            m = x["mons"][n]; was, m["hp"] = m["hp"], h
            if sd and h > 0 and not m["used"] and S.act[sd][sl]:               # what its HP says about the item we assumed
                u = S.act[sd][sl]; it = tid(u.mon.item or "")
                if it == "sitrusberry" and h <= .5 or it == "focussash" and h < .999: m["used"] = True      # eaten, used up, useless now or never there
            if h <= 0: x["dead"] += 1
        for sd in (0, 1):                                                      # fainted slots: replace while anyone is left on the bench
            x = v["s"][sd]; back = [n for n in (self.d["picks"] if sd == 0 else x["mons"]) if n not in x["act"] and (n not in x["mons"] or x["mons"][n]["hp"] > 0)]; k = len(back) + (4 - len(x["mons"]) if sd else 0)
            for sl in (0, 1):
                n = x["act"][sl]
                if n and x["mons"][n]["hp"] <= 0:
                    x["act"][sl] = None
                    if k > 0: self.need.append((sd, sl)); k -= 1
    def over(self):
        x, y = self.v["s"]; return x["dead"] >= 4 or y["dead"] >= 4
    def _need_txt(self): return ", ".join(f"{'ours' if sd == 0 else 'theirs'} {'left' if sl == 0 else 'right'}" for sd, sl in self.need)
    # ---- output
    def advice_data(self):
        S, pres = self.state(); x = self.v["s"][1]; prevs = [x["mons"][n]["prev"] if n else "entry" for n in x["act"]]; dist = self.md.predict(S, pres, prevs); return decide(S, dist, mega=not self._evolved(), model=DM.follow(self.md, S, pres)), dist, S
    def _say(self, a, S, side, sl):
        if a is None: return "-"
        if a[0] == "switch": return f"switch to {plain(a[1])}"
        foes = S.act[1 - side]; al = S.act[side][1 - sl]
        t = f" -> {plain(foes[a[2]].name)}" if a[2] in (0, 1) and foes[a[2]] else f" -> {plain(al.name)}" if a[2] == 2 and al else ""
        return a[1] + t
    def _evolved(self): return any(m["evo"] for m in self.v["s"][0]["mons"].values())
    def may_evolve(self, S):
        """our slots that could Mega Evolve this turn"""
        return [] if self._evolved() else [sl for sl in (0, 1) if S.act[0][sl] and S.act[0][sl].hp > 0 and S.act[0][sl].mon.mega]
    def stay(self, S, o, m):
        """text for a Pokemon that could Mega Evolve but should not yet"""
        q = [plain(S.act[0][sl].name) for sl in self.may_evolve(S) if m is None and o[sl] and o[sl][0] == "move"]; return f"{' and '.join(q)} without Mega Evolving" if q else ""
    def warnings(self, S, dist):
        """short notes about things that are easy to miss"""
        out = []
        for sl in (0, 1):
            u = S.act[0][sl]
            if u and u.hp > 0 and u.perish: out.append(f"Perish Song: {plain(u.name)} faints {'at the end of this turn' if u.perish == 1 else f'in {u.perish} turns'}" + (", and it is trapped" if trapped(S, 0, u) else " unless it switches out"))
            elif u and u.hp > 0 and trapped(S, 0, u): out.append(f"{plain(u.name)} is trapped: it cannot switch out")
            fo = sum(p for a, p in dist[sl].items() if a[0] == "move" and a[1] == "Fake Out") if dist[sl] else 0
            if fo >= .2: out.append(f"{plain(S.act[1][sl].name)} may use Fake Out ({100 * fo:.0f}%)")
        return out
    def advice(self):
        res, dist, S = self.advice_data(); v, o, mega = res[0]; out = []
        for sl in (0, 1):
            u = S.act[0][sl]
            if u and u.hp > 0: out.append(f">> {'LEFT ' if sl == 0 else 'RIGHT'} {plain(u.name)}: {self._say(o[sl], S, 0, sl)}" + ("  (Mega Evolve)" if mega == sl else "  (do NOT Mega Evolve yet)" if mega is None and sl in self.may_evolve(S) and o[sl][0] == "move" else ""))
        if len(res) > 1: out.append(f"   next best: {' + '.join(self._say(a, S, 0, i) for i, a in enumerate(res[1][1]) if a)}{', ' + self.stay(S, *res[1][1:]) if self.stay(S, *res[1][1:]) else ''} ({res[1][0] - v:+.2f})" + ("   <- very close call" if v - res[1][0] < .04 else ""))
        for sl in (0, 1):
            if dist[sl]: out.append(f"   {plain(S.act[1][sl].name)} will: " + ", ".join(f"{self._say(a, S, 1, sl)} {100 * p:.0f}%" for a, p in list(dist[sl].items())[:3]))
        return "\n".join(out + [f"   ! {t}" for t in self.warnings(S, dist)])
    def show(self):
        v = self.v
        for lab, x in zip(("ours:  ", "theirs:"), v["s"]):
            f = lambda n: f"{n} {100 * x['mons'][n]['hp']:.0f}%" + (f" {x['mons'][n]['st']}" if x["mons"][n]["st"] else "") + "".join(f" {k}{b:+d}" for k, b in x["mons"][n]["b"].items() if b)
            bench = [n for n in (self.d["picks"] if lab[0] == "o" else x["mons"]) if n not in x["act"]]; hid = 0 if lab[0] == "o" else 4 - len(x["mons"])
            print(f"   {lab} " + " | ".join(f(n) if n else "(empty)" for n in x["act"]) + "   back: " + ", ".join([f(n) if n in x["mons"] else f"{n} 100%" for n in bench] + ([f"{hid} unseen"] if hid else [])))
        w = [f"{v['wx']} ({v['wxt']})" if v["wx"] else "", f"{v['ter']} Terrain ({v['tert']})" if v["ter"] else "", f"Trick Room ({v['tr']})" if v["tr"] else "", f"our Tailwind ({v['s'][0]['tw']})" if v["s"][0]["tw"] else "", f"their Tailwind ({v['s'][1]['tw']})" if v["s"][1]["tw"] else ""]
        if any(w): print("   field:  " + ", ".join(x for x in w if x))
    def send_in(self):
        S, _ = self.state(); out = []
        for sd, sl in self.need:
            if sd: continue
            i = best_in(S, 0)
            if i is not None: n = S.bench[0].pop(i); out.append(plain(n.name))
        return out
    def finish(self, result):
        from .updater import record
        self.run()
        with (DATA / "observations.jsonl").open("a", encoding="utf-8") as h:
            for o in self.obs: h.write(json.dumps(o) + "\n")
        L = {k: dict(x) for k, x in (B.LEARNED or {}).items()}; x = self.v["s"][1]
        for n, m in x["mons"].items():
            form = foe_form(n, m["mega"]); prof = B.profile(form)[1]
            for mv in m["rev"]:
                if prof.get(mv, 0) < .15: L.setdefault(species(form)["name"], {})[mv] = .15
        B.set_learned(L); DM.save(self.md); record(self.d["opp"], self.d["picks"], result, list(x["mons"]), note=f"live {self.d['start']}", score=self.d.get("score"))
        (DATA / "matches").mkdir(exist_ok=True); (DATA / "matches" / f"{self.d['start']}.json").write_text(json.dumps({**self.d, "result": result}), encoding="utf-8"); self.f.unlink(missing_ok=True); return len(self.obs)

def play(opp=None, say=None, ask=input):
    f = DATA / "live.json"
    if say is not None or (f.exists() and not opp):
        if not f.exists(): raise SystemExit('No match in progress. Start with: python -m champs doubles play --opp "their six"')
        s = Session(); s.run()
    else:
        if not opp: opp = [x.strip() for x in ask("Their six Pokemon (comma separated): ").split(",") if x.strip()]
        if len(opp) != 6: raise SystemExit("I need all six Pokemon from team preview.")
        s = Session(opp); s.run(); best = choose_four(s.team, s.d["opp"], effects=effects()); lab = lambda o: f"{plain(o[0])} + {plain(o[1])}, back: {plain(o[2])}, {plain(o[3])}"
        print(f"\n>> LEAD {lab(best[0][1])}"); [print(f"   alternative: {lab(o)}") for _, o in best[1:3]]
        while True:
            try:
                t = ask("Enter to accept, or type your four (two leads first): ").strip(); p = [s.ours(x) for x in t.split(",")] if t else [plain(n) for n in best[0][1]]
                if len(set(p)) != 4: raise ValueError("Pick exactly four")
                if sum(s.byp[n].mega for n in p) > 1: print("   note: only one of them can Mega Evolve")
                break
            except ValueError as e: print(f"!! {e}")
        s.d["picks"] = p; s.save()
    def step(c):
        c = c.strip(); l = c.lower()
        if not c: return True
        if l == "help": print(HELP); return True
        if l == "quit": print("Match kept. Continue with: python -m champs doubles play"); return False
        if l == "undo": s.undo(); return True
        if l == "state": s.v and s.show(); return True
        if l in ("win", "loss"):
            if not s.v: raise ValueError("The match has not started")
            n = s.finish(l); print(f"Saved. Learned from {n} opponent decisions, the Pokemon you faced and the result."); return False
        if s.v is None and not l.startswith("sheet "): c = f"start / {', '.join(s.d['picks'][:2])} / {c}"
        s.say(c); return True
    def prompt():
        if s.v is None: return f"Their two leads, left first? (ours: {', '.join(s.d['picks'][:2])}): "
        if s.over(): print("Match over."); return "win or loss? "
        if s.need:
            q = s.send_in()
            if q: print(">> SEND IN: " + ", ".join(q))
            return f"Who comes in? ({s._need_txt()}): "
        print(); s.show(); print(s.advice()); return "What happened? "
    if say is not None:
        try: go = step(say)
        except ValueError as e: print(f"!! {e}"); return
        if go: print("(" + prompt().strip() + ")")
        return
    print("Type `help` for the format.")
    while True:
        try:
            if not step(ask(prompt())): return
        except ValueError as e: print(f"!! {e}")
        except (EOFError, KeyboardInterrupt): print("\nMatch kept. Continue with: python -m champs doubles play"); return
