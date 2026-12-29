import argparse, json, os, sys, time
from pathlib import Path

def split(x): return [s.strip() for s in x.split(",") if s.strip()] if x else []
def hp_list(x):
    r = []
    for s in split(x): n, _, h = s.partition(":"); r.append((n.strip(), float(h or 100)))
    return r

def main():
    if len(sys.argv) > 1 and sys.argv[1] == "doubles":
        os.environ["CHAMPS_FORMAT"] = "doubles"; from .doubles_cli import main as doubles; return doubles(sys.argv[2:])
    ap = argparse.ArgumentParser(prog="python -m champs", description="Pokemon Champions Singles toolkit"); sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("download", help="1. seed data (once per season)"); a.add_argument("--label", default=time.strftime("%Y-%m")); a.add_argument("--stats-url")
    a.add_argument("--replays", type=int, default=0, metavar="N", help="also fetch up to N public replays"); a.add_argument("--format", default="gen9championsbssregmd"); a.add_argument("--min-rating", type=int, default=0)
    a = sub.add_parser("build", help="2. create a team"); a.add_argument("--must", help="e.g. 'Garchomp,Primarina'"); a.add_argument("--ban"); a.add_argument("--top", type=int, default=60); a.add_argument("--seed", type=int, default=0); a.add_argument("--dry-run", action="store_true", help="show it without saving")
    a = sub.add_parser("pick", help="choose 3 at team preview"); a.add_argument("--opp", required=True)
    sub.add_parser("train", help="3. fit the battle model on data/replays")
    for c in ("predict", "observe"):
        a = sub.add_parser(c, help="3. opponent's next action + our best reply" if c == "predict" else "3. store what the opponent really did")
        a.add_argument("--me", required=True); a.add_argument("--opp", required=True); a.add_argument("--my-hp", type=float, default=100); a.add_argument("--opp-hp", type=float, default=100)
        a.add_argument("--opp-prev", choices=["entry", "attack", "status", "switch"], default="entry", help="opponent's previous action"); a.add_argument("--opp-revealed", help="moves seen so far on this Pokemon"); a.add_argument("--opp-bench", help="what can come in (seen, or from preview)")
        a.add_argument("--opp-last", help="move it used last turn, if it stayed in")
        if c == "predict": a.add_argument("--opp-locked", help="move it is locked into (Choice item)"); a.add_argument("--my-bench", help="'Garchomp:80,Mimikyu:100'")
        else: a.add_argument("--did", required=True, help="move name, or 'switch:Pokemon'")
    a = sub.add_parser("play", help="live match: picks, decides each turn, learns at the end"); a.add_argument("--opp", help="their six from team preview"); a.add_argument("--say", help="send one line to the match in progress and exit")
    a = sub.add_parser("ui", help="follow a match in the browser (Singles and Doubles, live or practice)"); a.add_argument("--port", type=int, default=5050); a.add_argument("--no-browser", action="store_true")
    a = sub.add_parser("record", help="4. store a match result"); a.add_argument("--opp", required=True); a.add_argument("--picks", required=True); a.add_argument("--opp-picks"); a.add_argument("--result", choices=["win", "loss"], required=True); a.add_argument("--log", help="Showdown log file: its turns also train the battle model"); a.add_argument("--note", default="")
    a = sub.add_parser("review", help="4. update beliefs, propose a swap"); a.add_argument("--apply", action="store_true"); a.add_argument("--threshold", type=float, default=.8); a.add_argument("--top", type=int, default=60)
    z = ap.parse_args()
    if z.cmd == "ui":
        from .ui.server import run; return run(z.port, not z.no_browser)
    from .dex import DATA, MOVES, tid, species
    if z.cmd == "download":
        from . import download as d
        d.download_stats(z.label, z.stats_url or d.STATS_URL)
        if z.replays: d.download_replays(z.format, z.replays, z.min_rating)
    elif z.cmd == "build":
        from .team_builder import Meta, export, save_team
        from .updater import facing
        m = Meta(top=z.top, seed=z.seed, facing=facing()); t = m.build(split(z.must), split(z.ban)); r = m.report(t); mons = [m.cands[i] for i in t]
        print("\n" + export(mons)); print("How often to bring: " + ", ".join(f"{x.name} {100 * p:.0f}%" for x, p in zip(mons, r["pick_rate"])))
        print("Hardest to answer:  " + ", ".join(f"{n} ({s:+.2f})" for n, s in r["threats"]) + "   (two best answers, -1 lose .. +1 win)")
        if not z.dry_run: save_team(mons); (DATA / "team.txt").write_text(export(mons), encoding="utf-8"); print(f"\nSaved to {DATA / 'team.json'} and team.txt")
    elif z.cmd == "pick":
        from .team_builder import Meta, load_team
        m = Meta.__new__(Meta); m.cands = load_team(); best, M = m.best_picks(list(range(6)), [species(o)["name"] for o in split(z.opp)])
        for p, n in best: print(f"{100 * p:3.0f}%  {', '.join(n)}")
    elif z.cmd == "play":
        from .live import play; play(split(z.opp), say=z.say)
    elif z.cmd == "train":
        from .battle_model import train; train()
    elif z.cmd in ("predict", "observe"):
        from . import battle_model as B
        from .team_builder import load_team, _stat_name
        md = B.load(); rev = split(z.opp_revealed)
        last = MOVES[tid(z.opp_last)]["name"] if tid(z.opp_last or "") in MOVES else None
        if last and last not in rev: rev.append(last)
        bad = [x for x in rev + split(z.opp_last) if tid(x) not in MOVES]
        if bad: raise SystemExit(f"Unknown move(s): {bad}")
        me = species(z.me)["name"]; opp = species(z.opp)["name"]; bench = {species(n)["name"]: 1.0 for n in split(z.opp_bench)}
        if z.cmd == "observe":
            w = z.did.split(":", 1); sw = w[0].strip().lower() == "switch" and len(w) == 2
            if not sw and tid(z.did) not in MOVES: raise SystemExit(f"Unknown move '{z.did}'")
            cat = "switch" if sw else "status" if MOVES[tid(z.did)]["cat"] == "Status" else "attack"; what = species(w[1])["name"] if sw else MOVES[tid(z.did)]["name"]
            if sw: bench.setdefault(what, 1.0)
            B.observe(dict(st=B.state(opp, me, z.opp_hp, z.my_hp, z.opp_prev, rev), actor=opp, foe=me, bench=bench, cat=cat, what=what)); print(f"Stored: {opp} -> {cat} {what}"); return
        pr, cat, st = md.predict(opp, me, z.opp_hp, z.my_hp, z.opp_prev, rev, (), bench, z.opp_locked, last)
        print(f"{opp} next turn" + ("   [untrained: hand-set priors + usage data. Run `train`]" if md.n == 0 else f"   [learned from {md.n:.0f} decisions]"))
        print("  " + "   ".join(f"{k} {100 * p:.0f}% (±{100 * s:.0f})" for k, (p, s) in cat.items()))
        for (k, w), p in list(pr.items())[:7]: print(f"   {100 * p:4.0f}%  {'switch to ' if k == 'switch' else ''}{w}")
        team = {t.name: t for t in load_team()} if (DATA / "team.json").exists() else {}; byb = {t.base: t for t in team.values()}
        get = lambda n: team.get(species(n)["name"]) or byb.get(species(n)["base"]) or B.infer_sets(_stat_name(n), 1)[0]
        print("Our options (one-turn lookahead; higher is better)")
        for v, k, w in B.advise(get(me), pr, opp, z.my_hp, z.opp_hp, [(get(n), h) for n, h in hp_list(z.my_bench)]): print(f"   {v:+.2f}  {'switch to ' if k == 'switch' else ''}{w}")
    elif z.cmd == "record":
        from . import updater as U
        r = U.record(split(z.opp), split(z.picks), z.result, split(z.opp_picks), z.note); print(f"Stored {'win' if r['win'] else 'loss'} with {', '.join(r['picks'])}")
        if z.log:
            from .download import anonymise
            f = DATA / "replays"; f.mkdir(exist_ok=True); n = f"own-{int(time.time())}.json"
            (f / n).write_text(json.dumps(dict(id=n, time=int(time.time()), weight=3.0, log=anonymise(Path(z.log).read_text(encoding="utf-8")))), encoding="utf-8"); print("Log stored; run `train` to use it.")
    elif z.cmd == "review":
        from .updater import review; review(z.threshold, z.apply, z.top)

if __name__ == "__main__":
    main()
