# The model behind Champs

How the tool chooses a team, reads the opponent and picks a move, with the formulas it really uses. Everything describes **Singles** unless it says otherwise; [section 10](#10-doubles) covers Doubles.

Diagrams use Mermaid and formulas use LaTeX. GitHub shows both. In VS Code, use a Markdown preview that supports Mermaid.

**Contents:** [1 Overview](#1-overview) · [2 Damage](#2-damage-and-the-1v1) · [3 Hidden sets](#3-what-we-cannot-see-sets-and-items) · [4 Opponent](#4-what-will-they-do) · [5 Speed](#5-who-moves-first) · [6 Decision](#6-choosing-our-action) · [7 Two-turn moves](#7-two-turn-moves) · [8 Picking three](#8-picking-three-at-team-preview) · [9 Learning](#9-learning-from-your-matches) · [10 Doubles](#10-doubles) · [11 How good is it?](#11-how-good-is-it) · [12 Limits](#12-limits)

## 1. Overview

It is not a neural network. It is a set of small probability models plus a damage calculator, so every recommendation can be traced back to numbers.

```mermaid
flowchart TD
  U["Usage stats"] --> S["Likely sets: moves, item, Speed"]
  R["3000 replays"] --> B["Opponent model"]
  R --> S
  S --> P["Pick three at team preview"]
  S --> D["Decision for this turn"]
  B --> D
  M["Your turns: moves, HP, who moved first"] --> T["Match state"]
  T --> D
  T --> V["Speed belief"]
  V --> D
  D --> A["Recommended action"]
  M --> L["After the match: learn"]
  L --> B
  L --> P
```

One turn, step by step:

```mermaid
sequenceDiagram
  participant You
  participant State as Match state
  participant Opp as Opponent model
  participant Dec as Decision
  You->>State: what both did, HP, who moved first
  State->>State: status, weather, items, Speed belief
  State->>Opp: threat, power, speed, habits
  Opp->>Dec: probability of each of their actions
  State->>Dec: possible Speeds with their weights
  Dec->>Dec: simulate every action of ours against every action of theirs
  Dec->>You: best action, runners-up, warnings
```

| Part | File |
|---|---|
| Damage, 1v1 | `champs/engine.py` |
| Side effects, items, two-turn moves | `champs/effects.py` |
| Likely sets | `champs/sets.py` |
| Opponent model | `champs/battle_model.py` |
| Memory of the match | `champs/memory.py` |
| Speed belief | `champs/speed.py` |
| Match state and decision | `champs/live.py` |
| Picking three, building a team | `champs/team_builder.py` |
| Learning from results | `champs/updater.py` |

## 2. Damage and the 1v1

**Stats** (level 50, stat points $p$, base stat $b$, nature $\nu$ = 0.9, 1 or 1.1):

$$
HP = b + p + 75 \qquad\qquad \text{other stats} = \lfloor (b + p + 20)\,\nu \rfloor
$$

**Damage** of one hit with power $BP$, attack $A$ and defense $D$:

$$
\text{dmg} = \Big( \Big\lfloor \tfrac{\lfloor 22 \cdot BP \cdot A / D \rfloor}{50} \Big\rfloor + 2 \Big) \times \text{weather} \times \text{roll} \times \text{STAB} \times \text{type} \times \text{burn} \times \text{other}
$$

The game rolls between 0.85 and 1. Decisions use the average, 0.925; the page shows the whole range. Abilities, items and stat stages change $BP$, $A$, $D$ or the last factor. The code rounds after each step, like the game.

**Screens and learned bulk.** Reflect, Light Screen and Aurora Veil halve physical or special damage while they last (critical hits and Infiltrator ignore them). The last factor also holds what this match has taught about their real set (section 3).

**The 1v1 score** $R(x, y)$ plays up to 12 turns. In the simple version $R_0$ both sides only attack. Each side uses the strongest move, or the one that wins the race if it can KO. It includes speed, priority, recoil, drain, Focus Sash, contact damage, poison, burn, Leftovers, weather, Trick Room and Choice locks.

$$
R(x,y) = \begin{cases} h_x - h_y & \text{if one of them faints} \\ \tfrac12 (h_x - h_y) & \text{if nobody does} \end{cases} \qquad R \in [-1, 1]
$$

$h_x$ and $h_y$ are the HP fractions left at the end. $R = 0.6$ means that we win and keep 60% of our HP.

**Plans.** If a side has a healing move or a move that raises its own stats, the 1v1 is also played with that side using it whenever it pays: healing if it gives back more than the next hit takes, boosting if the next hits are weak. Each side takes the better of its two plans, which gives $R_1$. Decisions use both:

$$
R = 0.27\,R_0 + 0.73\,R_1
$$

This is how the tool sees that Iron Defense and Body Press beat our Swords Dance.

## 3. What we cannot see: sets and items

**Moves.** Usage stats and replays give $p_m$, the chance that a Pokémon has move $m$. Once some moves are revealed, the others share the free slots. One number $\lambda$ scales the odds so that they add up:

$$
P(m \mid \text{seen}) = \frac{\lambda p_m}{1 - p_m + \lambda p_m}, \qquad \text{with } \lambda \text{ such that } \sum_{m \text{ not seen}} P(m \mid \text{seen}) = 4 - \#\text{seen}
$$

**Items.** Replays tell how often an item showed itself, and the usage stats fill in the part that stays hidden. During a match, Leftovers, Poison Heal, berries, Air Balloon and Knock Off update the item directly.

**Real bulk and power** (`bulk.py`). Every clean hit gives a ratio $q$ = real damage / expected damage. The prior over the true ratio $f$ comes from the spreads and items people use, plus a wide part for sets nobody lists:

$$
P(f \mid q_1, q_2, \dots) \propto P(f) \prod_i \Big[ 0.93\,\mathcal{N}(\log q_i;\ \log f,\ 0.055) + 0.04\,\mathcal{N}(\log q_i;\ \log 1.5 f,\ 0.055) + \text{noise} \Big]
$$

0.055 is the random roll, and 1.5 a critical hit. Damage is then multiplied by the average of $f$. Hits with healing, berries, recoil, several strikes or sand are left out.

**Complete sets** are the combinations of item, spread and four moves with the best score: the sum of their log-probabilities minus penalties for sets that make no sense, such as status moves with a Choice item.

## 4. What will they do?

A **hierarchical Bayesian model** predicts the class of their next action: attack, status or switch. It starts with what everybody does and moves to more specific situations.

The state $s$ before a turn has four parts:

| Part | Values |
|---|---|
| Threat: how hard we can hit them | under 50%, 50 to 99%, or KO |
| Power: how hard they can hit us | the same three |
| Faster | do they move first? |
| Previous action | just came in, attack, status, switch |

```mermaid
flowchart LR
  A["Everybody"] --> B["+ threat, power, faster"]
  B --> C["+ previous action"]
  C --> D["+ this species"]
  D --> E["+ this Pokemon in this match"]
  E --> F["+ memory of the match"]
```

At each level $l$, $c_l$ are the counts seen in that situation, $N_l$ is their sum, and $k_l$ says how much to trust the level above:

$$
p_l = \frac{c_l + k_l \, p_{l-1}}{N_l + k_l}
$$

With little data, $p_l$ stays close to the more general level. With a lot of data, the counts win. This is the average of a Dirichlet distribution whose prior is the level above. Replays chose $k = (10, 2000, 5, 300)$.

**Habits in this match.** $h$ counts what this Pokémon has already done, and status moves used in a row count extra (up to 4 more, times $k_r = 8$):

$$
p = \frac{k_h \, p_4 + h}{k_h + \sum h}, \qquad k_h = 20
$$

Here $p_4$ is the last of the four levels above.

**Memory of the match.** The tables above only know the last action. A small correction adds what has happened in this match. It works on four classes, so that Protect is separate from other status moves:

$$
P(k) \propto e^{\,\log p_k + W_k \cdot x}, \qquad k \in \{\text{attack, status, protect, switch}\}
$$

$p_k$ is the probability from the tables, and $x$ holds:

- what this Pokémon did the last times it faced **the same one of ours** (the most useful part);
- the last three actions of both sides, and how often each side attacks, protects or switches;
- the moves that both have shown, the HP, the threats, and how well their bench takes our most obvious move.

$W$ is a multinomial logit fitted on the replays, with about 300 numbers. A network 40 times bigger was not better (error 0.785 against 0.787), so size is not what was missing.

**Healing.** The chance to heal, $s$, is corrected by the HP that is left and by whether our next hit can KO:

$$
\text{logit}(s') = \text{logit}(s) + H \cdot z(\text{HP}, \text{threat})
$$

Without this, the tool expected Roost about as often at full HP as at half.

**Moves that would change nothing** (a stat already at +6, Stealth Rock that is already there) keep 5% of their probability. A move whose uses have run out gets zero.

**Which move**, given the class. Moves that are likely on the set and do more damage weigh more ($d_m$ damage, $h_{us}$ our HP):

$$
q_m \propto P(m \mid \text{seen}) \, e^{\beta \min(1,\, d_m / h_{us})}, \qquad
P(m) \propto \frac{c_m + k_m \, q_m}{\sum c + k_m} \cdot e^{\rho \,[m = \text{last move}]}
$$

$c_m$ counts how often the species used that move, and $\beta = 6$, $k_m = 1000$, $\rho = 0.5$. For status moves, the damage term is left out.

**Which switch.** Good players bring in whoever takes our most obvious move well, so that is what the model looks at:

$$
P(n) \propto P(n \text{ was picked})^{1.3} \; e^{\,0.5\,R(n,\,us) \;-\; 1.4\,d_{\text{obvious}} \;-\; 1.1\,d_{\text{best}} \;-\; 0.2\,d_{\text{last}} \;+\; \dots}
$$

$d$ is the share of $n$'s HP that our most obvious, best and last move would take (at most 1). Smaller terms cover immunity, its HP and whether we have seen it. These are the fitted weights, rounded.

If a Choice item is confirmed, they repeat their move or switch.

## 5. Who moves first

At the start, their Speed is an estimate. Every turn order you report corrects it.

```mermaid
flowchart LR
  A["Usage: nature and Speed points"] --> C["Possible Speeds with weights"]
  B["Chance of a Choice Scarf"] --> C
  C --> D["Bayes rule"]
  E["Who moved first, and our own Speed"] --> D
  D --> F["Corrected weights"]
  F --> G["Chance that we move first"]
```

Each hypothesis $i$ is a spread with or without a Choice Scarf, with weight $w_i$ and Speed

$$
v_i = \lfloor (b + p_i + 20)\,\nu_i \rfloor \times 1.5^{[\text{Scarf}]} \times \text{stages} \times \text{paralysis} \times \text{Tailwind} \times \text{weather ability}
$$

Our own Speed $v_{us}$ is known. If they moved first, Bayes' rule gives

$$
w_i' \propto w_i \times \begin{cases} 1 - \varepsilon & v_i > v_{us} \\ \tfrac12 & v_i = v_{us} \\ \varepsilon & v_i < v_{us} \end{cases} \qquad \varepsilon = 0.01
$$

and the other way round if we did. $\varepsilon$ leaves room for things like Quick Claw, so one strange turn never rules anything out. Under Trick Room, the order is read backwards.

**Example** (Meowscarada against Garchomp, 175 Speed): before any turn, we move first 78% of the time. If Garchomp moves first once, that falls to 3%, and the chance of a Choice Scarf goes from 22% to 97%.

**Where the information comes from**

- You answer *Who moved first?*
- One side fainted before it could act: the other one was faster.
- Both acted and one fainted: the one that fainted had moved first.
- A U-turn: the page knows which of the two Pokémon was hit.

Turns with different priority (Sucker Punch, Aqua Jet, Protect...) say nothing about Speed and are ignored.

## 6. Choosing our action

The tool simulates one full turn for each pair of actions. For our best four options it then plays **one more turn**, and it estimates the rest of the fight from there.

```mermaid
flowchart TD
  A["Each of our moves and switches"] --> S["Simulate the turn"]
  B["Each of their likely actions, with probability"] --> S
  G["Up to 3 Speed groups, with weight"] --> S
  S --> O["Order: priority, then Speed"]
  O --> H["Branches: hit or miss, burn, poison, flinch, stat drops"]
  H --> E["End of turn: poison, burn, sand, Leftovers"]
  E --> N["Next turn: our best action against what they would do then"]
  N --> V["Value of the position"]
  V --> M["Average, then choose the highest"]
```

Our action $a$ gets the average over their Speed groups $g$, their actions $o$ and the random branches:

$$
Q(a) = \sum_g w_g \sum_o P(o) \; \mathbb{E}\big[\, V(\text{position after } a, o, g) \,\big] - 0.205 \,[a \text{ is a switch}], \qquad a^* = \arg\max_a Q(a)
$$

Speeds that are faster and slower than the same ones of ours would give the same turn, so they are grouped. At most three groups are simulated.

**The second turn.** If both are still standing after the first turn, in the position $s'$:

$$
V_2(s') = \max_{a'} Q_1(s', a') - 0.14
$$

$Q_1$ is the same average, one turn ahead, with their actions predicted again from $s'$: what they did, their new HP, a Protect they just used. This is how the tool sees that attacking into Recover leads nowhere. The 0.14 corrects a bias: with one more turn, a position looks better than it is. If somebody fainted, $V$ is used directly.

**Value of a position.** A Pokémon that is alive is worth 0.763, plus up to 0.371 for its HP:

$$
\text{mat}(h) = \begin{cases} 0 & h \le 0 \\ 0.763 + 0.371\,h & h > 0 \end{cases}
$$

$$
V = \text{mat}(h_{us}) - \text{mat}(h_{opp}) + 0.237 \, R + T + \text{status} + \text{field}
$$

**Who is still needed.** $T$ compares everybody left on both sides ($A$ ours, $B$ theirs):

$$
T = 0.487 \, \underset{j \in B}{\text{mean}} \; \max_{i \in A} R(i,j) \;+\; 0.45 \, \underset{i \in A}{\text{mean}} \; \min_{j \in B} R(i,j)
$$

The first part asks whether each of theirs still has an answer among ours. It makes the tool protect the only Pokémon that beats one of theirs.

| Term | Value |
|---|---|
| Win / loss of the match | +3 / -3 |
| Somebody asleep or frozen | 0.35 against its side |
| Poisoned | 0.1 against its side (in favour with Poison Heal) |
| Stealth Rock | 0.13 per Pokémon left on the bench |
| Each layer of Spikes or Toxic Spikes | 0.07 per Pokémon left on the bench |
| Our move has no effect, or misses a target we knew was out of reach | -0.205, the same as a switch |
| Sucker Punch fails because they did not attack | -0.164 |
| A status move that changes nothing (healing at full HP, a stat at +6) | -0.13 |
| Healing again after a heal that led nowhere, or boosting again after they answered with the opposite boost | -0.105 for each time in a row |

- **We faint:** $R$ is that of the best Pokémon we can send in.
- **They faint:** they send in their best answer, weighted by the chance that they brought it.
- **Choice lock:** $R$ uses only the locked move, or a switch next turn if that is better.
- **U-turn and similar:** one simulation for each Pokémon we could bring in; the best one counts.

- **Haze** clears the stat stages of both sides. **Encore** locks them into their last move for the next turns.

The weights of $V$ were first fitted on 16668 positions from simulated battles, and then tuned in two rounds of 8000 battles: each battle plays with slightly different weights, and those that win more are kept. Section 11 has the final comparison.

**Emergency Exit.** A Golisopod that has not Mega Evolved leaves when a hit takes it from above half HP to half or less. In the look-ahead, that hit ends with somebody else in front of us: the likely newcomers for them, weighted by $P(\text{switch to } n)$, and the best one for us. If it leaves before moving, it does not move. The damage uses its normal form, which is less bulky than the Mega.

## 7. Two-turn moves

Dig, Fly, Bounce, Dive and Phantom Force make the user impossible to hit from the moment it disappears until it attacks.

```mermaid
stateDiagram-v2
  [*] --> Normal
  Normal --> Away: turn 1, it disappears
  Away --> Normal: turn 2, it attacks
  Away --> Normal: it flinches or cannot act
```

That covers exactly one of our two moves, and Speed decides which one:

| | Turn 1 | Turn 2 |
|---|---|---|
| **They are faster** | already away: our move **misses** | already attacked: our move **hits** |
| **We are faster** | not away yet: our move **hits** | still away: our move **misses** |

So the tool:

1. Keeps the move in the match state after turn 1. Type the move in both turns, for example `Moonblast / Phantom Force / 100 100` and then `Moonblast / Phantom Force / 45 55`.
2. In turn 2, knows their action with certainty: $P(\text{Phantom Force}) = 1$. They cannot switch either.
3. In turn 1, already counts the hit that comes next. It compares staying with switching to each $z$ on our bench, where $\Delta\text{mat}$ is the change in value after the hit:

$$
V_{\text{next}} = \max\Big( \Delta\text{mat}_{\text{stay}} + 0.237\,R_{\text{stay}}, \;\; \max_z \big[ \Delta\text{mat}_z + 0.237\,R_z - 0.205 \big] \Big)
$$

- A few moves still hit: Earthquake against Dig (double damage), Surf against Dive (double), Thunder and Hurricane against Fly and Bounce. No Guard always hits.
- Solar Beam, Meteor Beam and Electro Shot also take two turns, but the user can be hit. Sun, rain (Electro Shot) or a Power Herb make them immediate.
- These are game rules, not learned: among 3000 replays, only one Pokémon used Phantom Force and none used Dig or Fly.

## 8. Picking three at team preview

There are 20 ways for each side to pick three out of six. For each pair of picks $(a, b)$, with $M_{ij} = R(i, j)$:

$$
P_{ab} = 0.486 \, \underset{j \in b}{\text{mean}} \; \max_{i \in a} M_{ij} + 0.514 \, \underset{i \in a}{\text{mean}} \; \min_{j \in b} M_{ij} + \sum_{i \in a} w_i - \sum_{j \in b} u_j
$$

The first part says how well we answer each of theirs, and the second how well each of ours resists their best answer. $w$ and $u$ come from your own results (section 9).

```mermaid
flowchart LR
  A["36 one-on-one scores"] --> B["20 x 20 table"]
  C["Your results: w and u"] --> B
  B --> D["Solve the zero-sum game"]
  D --> E["Probability of each pick"]
  E --> F["Suggested three, lead first"]
```

The table is a **zero-sum game**, solved with multiplicative weights: both sides repeatedly give more weight to picks that would have done better.

$$
x_a \propto e^{\eta \sum_t (P y_t)_a}, \qquad y_b \propto e^{-\eta \sum_t (x_t^{\top} P)_b}
$$

The average of $x$ over 2000 rounds is close to the Nash equilibrium, a choice they cannot exploit even if they know it. The lead is the one of the three with the best average 1v1, plus 0.325 times its worst one.

**Building a team** (`build`) solves the same game against 250 sampled teams. It then searches for the six with the best average, with extra weight on the worst 20% of the teams.

## 9. Learning from your matches

```mermaid
flowchart TD
  W["We won / We lost"] --> A["Their decisions: counts of the opponent model"]
  W --> B["New moves become possible"]
  W --> C["Result: effect of each Pokemon"]
  C --> D["Next team preview"]
  A --> E["Next match"]
  B --> E
```

**Decisions.** Each action of theirs is added to the counts $c$ of section 4. Your own turns weigh 3 (4 when the opponent has a score, 6 when it is at least yours), replays of players rated 1250 or more weigh 4, and other replays weigh 1. The second half of a two-turn move is not counted, because it is not a choice.

**Results.** A Bayesian logistic regression estimates what each Pokémon adds:

$$
P(\text{win}) = \sigma\Big( b_0 + b_1 V + \sum_{i \in \text{our three}} w_i - \sum_{j \in \text{their three}} u_j \Big), \qquad \sigma(z) = \frac{1}{1 + e^{-z}}
$$

Here $V$ is how good the matchup of the two picks looked, as in section 8. The priors $w, u \sim \mathcal{N}(0, 0.5^2)$ keep every effect near zero until there is evidence. `review` recommends a swap only after 10 matches and when $P(\text{better}) \ge 0.8$.

**Tier and score as a reward.** Master Ball shows both scores at the start, $s_{us}$ and $s_{opp}$. They enter the same regression, together with a term for tiers below Master Ball, where opponents are easier:

$$
P(\text{win}) = \sigma\Big( \dots + g \, \frac{s_{us} - s_{opp}}{100} + e\,[\text{tier below Master Ball}] \Big), \qquad g \sim \mathcal{N}(0.3, 0.3^2), \quad e \sim \mathcal{N}(0.3, 0.5^2)
$$

$g$ starts as a guess, because the game does not publish how its score works (in chess Elo it would be 0.58), and is learned from your matches. The **reward** of a match is

$$
r = [\text{win}] - P(\text{win})
$$

Beating a stronger player gives a big positive reward, and losing to a weaker one a big negative one. This is also what moves the weights $w$ and $u$: the gradient of the regression is the sum of $r \cdot x$ over the matches, as in simple reinforcement learning.

The reward teaches **which Pokémon to pick**, not which move to use. One match gives one reward for about nine decisions, so thousands of matches would be needed to know which move deserved it. That kind of learning belongs in the simulator.

**Speed evidence lasts one match.** The next opponent starts again from the usage stats.

**Full training** (`python -m champs train`) splits the replays by date: 70% to count, 15% to choose the settings, and the newest 15% only to measure. Then it counts everything again for the final model.

## 10. Doubles

Doubles has its own engine and shares the ideas:

| | Singles | Doubles |
|---|---|---|
| Classes of action | attack, status, switch | attack, status, protect, switch |
| Also predicts | move, switch | move, target, switch |
| Decision | all actions, two turns ahead, then the position score | best action pairs against their most likely pairs, one turn ahead, then a position score |
| Picking | 3 of 6 | 4 of 6, compared with quick playouts |
| Learned Speed, two-turn moves, items, side effects, memory of the match | yes | **not yet** |

## 11. How good is it?

**Predicting the opponent**, on the newest 15% of the replays. Log-loss measures how surprised the model is: lower is better.

| Prediction | Model | Simple baseline | Gain (95% interval) |
|---|---|---|---|
| Attack, status or switch | 0.824 | 0.953 | 0.129 (0.114 to 0.144) |
| Which move | 1.104 | 1.433 | 0.329 (0.294 to 0.370) |
| Which switch | 1.257 | 1.277 | 0.020 (0.007 to 0.034) |

What the memory of the match adds, on the same replays (here Protect is a class of its own):

| Prediction | With memory | Without | Gain (95% interval) |
|---|---|---|---|
| Attack, status, Protect or switch | 0.818 | 0.871 | 0.053 (0.042 to 0.067) |
| Which switch | 1.175 | 1.257 | 0.083 (0.056 to 0.108) |
| Will it heal (Pokémon that can) | 0.358 | 0.427 | 0.069 (0.054 to 0.084) |

Once we know that they use a move, the first guess is the exact move 59% of the time. Without memory, predicting **which Pokémon** they switch to was barely better than the baseline.

**Who moves first**, on 7162 turns of the newest 1200 replays (`tests/check_speed.py`):

| Situation | Fixed set (before) | Usage only | Learned (now) |
|---|---|---|---|
| Nothing seen yet | 87.5% | 88.8% | 88.8% |
| After seeing at least one turn order | 89.7% | 90.3% | **98.0%** |

Here the Speed of both sides is unknown. In your matches ours is known, so the estimate should be at least as good.

A likely Choice Scarf is less certain: in the same replays, about a third of the calls made with 90% confidence were contradicted later. That is why the page shows it as a percentage, and the tool does not assume a locked move until you confirm the item.

**Playing.** Old and new version, with the same team against the same opponents, in the real Showdown simulator. The "ranked-like" opponent attacks like the previous version of this tool, and switches and protects as often as people do in replays. The old version was trained on all the replays; the new one, for a fair test, only on the oldest 70%.

| Opponent | Battles | Before | Now | Difference (95% interval) |
|---|---|---|---|---|
| Ranked-like | 1000 | 70.3% | 73.4% | +3.1 points (+0.2 to +6.0) |
| Previous version of the tool | 500 | 62.7% | 64.8% | +2.1 points (-2.1 to +6.3) |
| **Both** | 1500 | 67.8% | **70.5%** | **+2.8 points (+0.4 to +5.1)** |

The next version added hazards after a KO, screens, uses left, healing by HP, learned bulk and longer 1v1 plans. It was compared with the version above on 5000 new battles, not used for tuning:

| Opponent | Battles | Before | Now | Difference (95% interval) |
|---|---|---|---|---|
| Ranked-like | 2977 | 77.2% | 77.2% | 0.0 points (-1.5 to +1.5) |
| Previous version of the tool | 1027 | 61.9% | 64.4% | +2.4 points (-0.3 to +5.2) |
| First version of the tool | 996 | 67.9% | 72.1% | +4.2 points (+1.5 to +6.9) |
| **All** | 5000 | 72.3% | **73.6%** | **+1.3 points (+0.1 to +2.5)** |

So the gain is small, and it only shows against opponents that choose their moves carefully. The simulator cannot measure two of the changes: it reports the true HP after a KO, so the hazard fix makes no difference there, and its opponents always use common sets, so there is no unusual bulk to learn.

In the first comparison, tested separately, neither the memory nor the second turn showed a clear gain: the improvement came from the combination. These opponents are programs, so expect a different win rate on the ladder.

## 12. Limits

- Emergency Exit is part of the look-ahead in Singles only when a direct hit triggers it, not for poison, recoil or entry hazards. In Doubles you can enter it, but the advice does not expect it.
- It looks two turns ahead. Longer plans, such as setting up twice or stalling, are only estimated through the 1v1.
- The 1v1 knows healing and boosting, but not Substitute, Protect, or poison used as a plan.
- It assumes they act like the average player in that situation, plus their habits in the match. It does not look for bluffs.
- The usage stats and replays come from Pokémon Showdown, not from the in-game ladder.
- Random critical hits are not simulated.
- Screens, uses left, healing by HP and learned bulk exist only in Singles.
- If you do not say who moved first and it cannot be worked out, the Speed stays an estimate.
