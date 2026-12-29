"""python -m champs doubles <command>"""
import argparse, time
def main(argv):
    ap = argparse.ArgumentParser(prog="python -m champs doubles", description="Pokemon Champions Doubles (bring 6, pick 4)"); sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("download", help="1. seed data (once per season)"); a.add_argument("--label", default=time.strftime("%Y-%m")); a.add_argument("--stats-url", default="https://data.pkmn.cc/stats/gen9championsvgc2026.json")
    a.add_argument("--replays", type=int, default=0); a.add_argument("--format", default="gen9championsvgc2026regmd"); a.add_argument("--min-rating", type=int, default=0)
    a = sub.add_parser("build", help="2. create a team (about 2 minutes)"); a.add_argument("--must"); a.add_argument("--ban"); a.add_argument("--top", type=int, default=60); a.add_argument("--seed", type=int, default=0); a.add_argument("--dry-run", action="store_true")
    sub.add_parser("train", help="3. fit the battle model on data/doubles/replays")
    a = sub.add_parser("pick", help="choose 4 at team preview"); a.add_argument("--opp", required=True)
    a = sub.add_parser("play", help="live match"); a.add_argument("--opp"); a.add_argument("--say")
    a = sub.add_parser("record", help="4. store a result by hand"); a.add_argument("--opp", required=True); a.add_argument("--picks", required=True); a.add_argument("--opp-picks"); a.add_argument("--result", choices=["win", "loss"], required=True); a.add_argument("--note", default="")
    a = sub.add_parser("review", help="4. update beliefs, propose a swap"); a.add_argument("--apply", action="store_true"); a.add_argument("--threshold", type=float, default=.8); a.add_argument("--top", type=int, default=60)
    z = ap.parse_args(argv); sp = lambda x: [s.strip() for s in x.split(",") if s.strip()] if x else []
    from .dex import DATA, species
    DATA.mkdir(parents=True, exist_ok=True)
    if z.cmd == "download":
        from . import download as d
        d.download_stats(z.label, z.stats_url)
        if z.replays: d.download_replays(z.format, z.replays, z.min_rating)
    elif z.cmd == "build":
        from .doubles_team import DoublesMeta, export, save_team
        from .updater import facing
        M = DoublesMeta(top=z.top, seed=z.seed, facing=facing()); must = [species(x)["name"] for x in sp(z.must)]; T = M.build(must, [species(x)["name"] for x in sp(z.ban)]); m = [M.cands[i] for i in T]; print("\n" + export(m))
        if not z.dry_run: save_team(m); (DATA / "team.txt").write_text(export(m), encoding="utf-8"); print(f"Saved to {DATA / 'team.json'} and team.txt")
    elif z.cmd == "train":
        from .doubles_model import train; train()
    elif z.cmd == "pick":
        from .doubles_team import choose_four, load_team
        for v, o in choose_four(load_team(), [species(x)["name"] for x in sp(z.opp)])[:4]: print(f"{100 * v:3.0f}% in quick playouts   lead {o[0]} + {o[1]}   back {o[2]}, {o[3]}")
    elif z.cmd == "play":
        from .doubles_live import play; play(sp(z.opp), z.say)
    elif z.cmd == "record":
        from .updater import record
        r = record(sp(z.opp), sp(z.picks), z.result, sp(z.opp_picks), z.note); print(f"Stored {'win' if r['win'] else 'loss'} with {', '.join(r['picks'])}")
    elif z.cmd == "review":
        from .updater import review; review(z.threshold, z.apply, z.top)
