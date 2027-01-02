# Champs

Pokémon Champions toolkit for Singles (bring 6, pick 3) and Doubles (bring 6, pick 4). Python 3.10+, numpy and Flask (Flask is only for the browser UI).

```bash
conda env create -f environment.yml                 # first time
conda env update -n pokemon -f environment.yml      # if the environment already exists
conda activate pokemon
```

Run everything from this folder. How the model works, with diagrams and formulas: [MODEL.md](MODEL.md). New here? Practise a full match first with [DRY_RUN.md](DRY_RUN.md).

| Step | Command |
|---|---|
| 1. Seed data (once per season) | `python -m champs download --replays 3000` |
| 2. Create a team | `python -m champs build` (options: `--must "Garchomp-Mega-Z"`, `--ban "Mimikyu"`) |
| **Live match in the browser** | `python -m champs ui` (Singles and Doubles, live or practice) |
| **Live match** in the terminal | `python -m champs play --opp "<their 6>"` picks three, decides each turn, and updates every module when you type `win` or `loss` |
| At team preview only | `python -m champs pick --opp "Primarina,Hippowdon,Salamence,Gholdengo,Mimikyu,Corviknight"` |
| 3. Train the battle model | `python -m champs train` |
| 3. Predict the opponent's turn | `python -m champs predict --me Primarina --opp Garchomp --my-hp 80 --opp-prev attack --opp-revealed "Earthquake" --opp-bench "Corviknight,Mimikyu" --my-bench "Dragonite:100"` |
| 3. Store what they really did | same flags, `observe ... --did "Stealth Rock"` or `--did "switch:Mimikyu"` |
| 4. Record a match | `python -m champs record --opp "<their 6>" --picks "<our 3>" --opp-picks "<their 3>" --result win` (Showdown games: add `--log file.log`) |
| 4. Update the team | `python -m champs review`, then `review --apply` |

Names use Showdown spelling (`Garchomp-Mega-Z`, `Ninetales-Alola`). `--opp-prev` is entry, attack, status or switch.

## Browser UI
`python -m champs ui` opens http://127.0.0.1:5050 (`--port` to change it). Only this computer can reach it.

1. Choose Singles or Doubles, and **Live** or **Practice**. Practice works on a copy in `practice/`, refreshed at every new practice match, and never trains your real model.
2. Enter their six (or paste them with commas) and, if you like, your tier. In Master Ball and above, also both scores shown at the start. Then confirm our picks, then click their lead.
3. Each turn, click what each Pokemon did: move, switch, *Did not act*, *We / They Mega Evolved*. **We did what the tool said** fills in our side.
4. Enter the HP at the end of the turn. Ours is in points: type what is left and it is converted (`90 / 180 = 50%`). The max comes from `team.json`; correct it once if the game shows another number. Theirs is in %.
5. **Who moved first?** (Singles, optional) teaches the tool how fast their Pokémon is. Often it works it out alone, for example when somebody faints before acting.
6. After a KO, choose who comes in. *Undo* takes back the last step. *We won / We lost* saves the match and trains the model; *Abandon* does neither and keeps the match in `abandoned/`.

The UI and the terminal share the same match file, so you can switch between them at any time.

## Doubles

Every command has a Doubles version: add `doubles` after `champs`. Data lives in `data/doubles`, separate from Singles. Practise first with [DRY_RUN_DOUBLES.md](DRY_RUN_DOUBLES.md).

| Step | Command |
|---|---|
| 1. Seed data | `python -m champs doubles download --replays 3000` |
| 2. Create a team (about 2 minutes) | `python -m champs doubles build` (`--must`, `--ban`) |
| 3. Train the battle model | `python -m champs doubles train` |
| Live match | `python -m champs doubles play --opp "<their 6>"` |
| Preview only | `python -m champs doubles pick --opp "<their 6>"` |
| 4. Results and swaps | `python -m champs doubles review`, `doubles record` |

- **Engine** (`doubles.py`): plays out full 2v2 turns: spread damage, Protect, Fake Out, redirection, Tailwind, Trick Room, weather, terrain, Intimidate, Helping Hand, screens, guards and pivots.
- **Decision:** tries our action pairs against the most likely pairs of theirs, one turn ahead.
- **Battle model** (`doubles_model.py`): per opposing Pokémon, attack / status / protect / switch, then move, target and switch. Moves of a Pokémon that has just come in are counted apart, because Fake Out only works then.
- **Mega or not**: both are tried every turn. Before it Mega Evolves a Pokémon keeps its normal stats and ability, so Dragonite with Inner Focus can use Tailwind through Fake Out. Speed gaps under about 12% are played in both orders. Perish Song, Shadow Tag and eaten berries are followed. The five best choices are also judged by the turn after. In 7000 fresh simulated battles against an opponent that uses Fake Out, Protect and switches as often as people, this version won 76.4% against 73.8% for the one before (difference +2.6, 95% range +1.3 to +3.9).
- **Team** (`doubles_team.py`): static search, then thousands of quick playouts decide between finalists.
- **Limits:** one turn ahead only; Perish Song, Encore, Taunt and Imprison plans are barely valued; item and spread guesses come from usage.

## Data sources
- Usage: data.pkmn.cc, a mirror of Smogon's monthly Pokémon Showdown stats (aggregated stats are public domain).
- Turn logs: the documented Showdown replay API. At most one request per second (3000 replays take about 50 minutes), resumable, player names removed.
- `data/dex.json`: exported from Showdown's open-source data with `tools/build_dex.js`. Rebuild it when a new regulation adds Pokémon.
- OP.GG is not used: its Terms of Use prohibit scraping and automated scripts.

## How it works
- **Sets** (`sets.py`): the source gives separate percentages, so full sets are inferred and incoherent ones rejected.
- **Team** (`team_builder.py`): scores every 1v1, samples realistic opposing teams, solves the pick-3 game as a zero-sum game against each, and searches for the best six. Enforces species clause, item clause and at most two Megas.
- **Battle model** (`battle_model.py`): the state is (KO threat, our own KO power, who is faster, previous action). A chain of Dirichlet-multinomials gives P(attack / status / switch): global, then matchup, then previous action, then species. Moves combine a posterior over the four hidden slots with damage.
- **Updater** (`updater.py`): Bayesian logistic regression on results. It recommends a swap only after 10 matches and with P(better) >= 0.8.

- **Side effects** (`effects.py`, Singles): chances to poison, burn, flinch or change stats; poison damage per turn, Poison Heal, hazards, weather, Protect, Substitute and Libero / Protean. Chances were checked against 6000 replays.
- **Items:** what each Pokémon usually holds comes from the replays (`data/seen_items.json`, written by `train`) and the usage stats. During a match the tool notices Leftovers, Poison Heal, eaten Sitrus Berries, Knock Off and popped Air Balloons, and you can correct it under *Status, item*.
- **Emergency Exit (Golisopod that has not Mega Evolved):** when a hit can take it to half HP, the turn form asks who came in after it, also in the turn it came in. Type the HP it left with and the HP of the newcomer. The advice counts that it leaves (Singles only). In the terminal: `Thunderbolt / switch Golisopod / 100 80 / opp in Heatran, opp out 38`. For Eject Button and Red Card, use "Left again" in the closed section.
- **U-turn, Flip Turn, Volt Switch...:** if the pivot moves first, the other move hits the newcomer; if it moves second, it hits the one that leaves. Our own pivots come with who to bring in.
- **Contact:** Rough Skin, Iron Barbs, Rocky Helmet, Aftermath, Static, Flame Body, Poison Point, Spiky Shield and similar. High Jump Kick costs half of our HP when it misses or is blocked.
- **Choice items:** the tool knows we stay locked into a move, and a move that does nothing costs a turn, like a switch.
- **Two-turn moves** (Dig, Fly, Phantom Force, Dive, Bounce): record the move in both turns. In between, the tool knows that they cannot be hit, cannot switch and will attack; the page fills in the second turn.
- **Speed** (`speed.py`): starts from the usage stats and is corrected by every turn order. After one order, it is right about who moves first 98% of the time in replays (90% before). Trick Room and Tailwind are followed too.
- **Stronger players:** replays rated 1250 or more count four times in training.
- **Memory** (`memory.py`, Singles): the model remembers the match: what each Pokémon did the last times it faced the same one of ours, the last actions of both sides and the moves we have shown. It expects them to bring in whoever resists our most obvious move.
- **Healing, boosts and screens** (Singles): healing is predicted from the HP they have left. The tool sees when healing or boosting leads nowhere, counts how many uses each move has left, and halves damage behind Reflect, Light Screen and Aurora Veil. Correct screens on the page or with `screens opp none`.
- **Real bulk** (`bulk.py`, Singles): the damage you type shows how bulky and strong each of theirs really is, from the first hit on, and the next estimates follow. Healing, draining moves, sand, burns, berries, screens and critical hits are taken out first. A hit that knocks out counts as "at least this much". Tell the page when a move **missed**, was a **critical hit**, or a **Sitrus Berry** was eaten (terminal: `me missed`, `opp crit`, `opp ate`).
- **Several likely items** (Singles): until a hit or the game tells more, the advice is an average over the items it probably holds. Focus Sash and Sturdy count with their real chance, and a KO that depends on the damage roll counts as a chance.
- **New items** (`hidden.py`): the usage stats are a month old, so they miss new items. `train` estimates how often each Pokémon holds Choice Band, Choice Specs or Assault Vest from the damage in the replays (`data/hidden_items.json`).
- **What an attack would do** (Singles): the opponent model learned from replays that people rarely use an attack that does nothing, and often use a priority move that knocks out or First Impression when they have just come in.
- **Sleep and Yawn** (Singles): sleep costs one or two turns in Champions. After Yawn the tool warns that the target falls asleep at the end of the next turn unless it leaves.
- **Entry hazards:** the damage is taken off as soon as somebody comes in, also after a KO, and the HP box is filled in with it.
- **Haze and Encore:** Haze clears the stat changes of both sides. After our Encore, the tool expects the same move again; if it failed or ended, correct it on the page (or type `opp enc none`).

- **Score** (`updater.py`): with both Master Ball scores, a win against a stronger player is worth more, and what strong players do counts more in training (4 instead of 3, or 6 if their score is at least yours). Wins in Great Ball or Ultra Ball are not taken as proof that the team is better. Everything works without it.

## Known limits
- Doubles does not use the Singles side effects yet: no secondary effects, growing Toxic damage, Poison Heal, Libero, learning from the damage it sees, Choice-lock planning, learned Speed or two-turn moves.
- The 1v1 engine only trades attacks. It undervalues hazards, stall and setup (for example Hippowdon and Toxapex). Use `--must` for those.
- Showdown players are not the in-game ladder.
- `play` looks two turns ahead (in Doubles only for its five best choices) and then estimates the rest of the fight. In 5000 simulated battles version "2026-12-30 seen" won 72.6%, against 71.1% for the version before (difference +1.5, 95% range +0.4 to +2.6); people are harder.

## Tests
`tests/check_ui.py singles`, `tests/check_ui.py doubles`, `tests/check_ui.py hp`, `tests/check_effects.py`, `tests/check_items.py`, `tests/check_turns.py`, `tests/check_memory.py`, `tests/check_plans.py`, `tests/check_exit.py`, `tests/check_seen.py`, `tests/check_doubles.py`, `tests/check_score.py` and `tests/check_updater.py` need nothing else. `tests/check_speed.py` measures the Speed predictions and needs the downloaded replays.

The others need Node, a built pokemon-showdown checkout and @smogon/calc: `tests/check_damage.py`, `tests/make_jobs.py` + `tests/simulate.js`

`tests/simulate_doubles.js` plays Doubles battles in the Showdown simulator, and `tests/check_live_doubles.py` types them into the live session to check its bookkeeping.

`tests/simulate_policy.js` lets the decision engine play full battles in the Showdown simulator.

## Live match input
`our action / their action / our HP  their HP  / extras`, for example `Moonblast / Earthquake / 62 35 / opp mega`. Type `help` during a match for everything else. `undo` fixes a typo, and a closed terminal loses nothing: run `python -m champs play` to continue.
