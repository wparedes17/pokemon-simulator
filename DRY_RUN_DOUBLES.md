# Dry run: practise a live Doubles match

> **Prefer clicking?** Run `python -m champs ui`, choose **Practice**, and follow the same match with buttons. You can skip sections 0 and 4: the UI makes its own practice copy.

A full practice match with no game open. It takes about 5 minutes.
You type the lines marked **Type**. The rest is real output from the tool.

Once you train the Doubles model, your suggestions will differ a little from these. Keep typing the lines below anyway.

## 0. Set up a practice folder

Run this from your `pokemon` folder. A fake win stays in the copy and never trains your real model.

```bash
mkdir -p dryrun/doubles
cp data/doubles/stats.json data/doubles/team.json dryrun/doubles/
export CHAMPS_DATA=dryrun
```

This example uses the first Doubles team: Dragonite-Mega, Gholdengo, Raichu-Mega-Y, Primarina, Arcanine-Hisui, Rillaboom.

## 1. Team preview

**Type:**

```bash
python -m champs doubles play --opp "Sneasler,Rillaboom,Incineroar,Charizard,Whimsicott,Garchomp"
```

It thinks for a few seconds, then suggests four Pokémon, the two leads first:

```
>> LEAD Dragonite + Rillaboom, back: Gholdengo, Arcanine-Hisui
```

**Type** the four used in this example (in a real match, press Enter to accept):

```
Dragonite, Rillaboom, Primarina, Arcanine-Hisui
```

Now their two leads, **left one first**. **Type:** `Whimsicott, Charizard`

## 2. How to report a turn

Always the same order: **left before right, ours before theirs.**

```
our left / our right / their left / their right / HP HP HP HP / extras
```

- **HP:** four percentages at the END of the turn: our left, our right, their left, their right. `0` = fainted or empty.
- **`>1` or `>2`:** the target. 1 = the left Pokémon on the other side, 2 = the right one. Optional for them, but it helps the model learn.
- **Short names work:** `heat` is enough for Heat Wave.
- **`ok` replaces both of our actions** when we did what the tool said: `ok / tail / heat / 100 100 100 86`.

This guide writes our moves in full, because your suggestions may differ. In real matches, use `ok`.

## 3. Play the match

```
   ours:   Dragonite 100% | Rillaboom 100%   back: Primarina 100%, Arcanine-Hisui 100%
   theirs: Whimsicott 100% | Charizard 100%   back: 2 unseen
   field:  Grassy Terrain (5)
>> LEFT  Dragonite: Tailwind  (Mega Evolve)
>> RIGHT Rillaboom: Fake Out -> Charizard
   Whimsicott will: Protect 27%, Moonblast -> Rillaboom 25%, Moonblast -> Dragonite 20%
   Charizard will: Heat Wave 53%, Protect 22%, Solar Beam -> Rillaboom 5%
```

**Turn 1.** Both sides use Tailwind. Charizard Mega Evolves, but Fake Out makes it flinch. **Type:**

```
tail / fake>2 / tail / - / 100 100 100 86 / mega2
```

- `-` means it did not act.
- `mega2` = their **right** Pokémon Mega Evolved (`mega1` = left).

The tool tracks the field by itself:

```
   field:  Sun (4), Grassy Terrain (4), our Tailwind (3), their Tailwind (3)
```

**Turn 2.** First, a wrong line on purpose. **Type:** `heat / sw arcanine / moon>2 / weather>2 / 100 60 7 86`

The last number is wrong. **Type:** `undo`, and then the correct line:

```
heat / sw arcanine / moon>2 / weather>2 / 100 60 7 68
```

`sw` = switch. The second HP value is Arcanine's, because it is there at the end of the turn.

**Turn 3.** Whimsicott protects. We knock out Charizard. **Type:**

```
heat / head>2 / protect / solar>2 / 100 66 13 0
```

```
Who comes in? (theirs right):
```

**Type:** `Sneasler`

**Turn 4.** Heat Wave knocks out Whimsicott. **Type** the turn, then who comes in:

```
heat / extreme>2 / moon>2 / fake>2 / 100 39 0 48
Incineroar
```

Incineroar's Intimidate is added for you: the tool shows `atk-1` on both of our Pokémon.

**Turn 5.** Arcanine protects itself and Heat Wave knocks out Sneasler. **Type:**

```
heat / protect / fake>2 / close>2 / 100 45 89 0
```

They have nobody left on the bench, so the tool does not ask who comes in. From now on their right slot is empty: its action is `-` and its HP is `0`.

**Turn 6.** **Type:**

```
dragon>1 / head>1 / darkest>2 / - / 100 45 0 0
win
```

```
Saved. Learned from 10 opponent decisions, the Pokemon you faced and the result.
```

If you see this, the dry run worked.

## 4. Go back to your real data

```bash
unset CHAMPS_DATA
rm -r dryrun
```

**Do this before a real match.** Otherwise the match is saved in the practice folder.

## Cheat sheet for a real match

| Situation | Type |
|---|---|
| We followed the tool | `ok / moon>1 / protect / 80 100 45 0` |
| They switched | `ok / sw incineroar / heat / 100 90 80 100` |
| Pivot: Parting Shot, U-turn, Flip Turn | `ok / parting shot>1 + sneasler / heat / 100 90 100 80` |
| Did not act, or empty slot | `-` |
| Their Mega Evolution | add `/ mega1` or `/ mega2` |
| Ours could Mega Evolve but did not | add `/ nomega1` or `/ nomega2` |
| Comes in, is hit and leaves again (Emergency Exit) | `sw golisopod + heatran` as the action |
| Forced out before it could act | `- + primarina` |
| Status | add `/ opp1 brn` or `/ me2 par` (`ok` = cured) |
| A stat change that the tool does not show | add `/ opp2 atk+2` |
| Fix the field | add `/ wx none`, `/ terr none`, `/ tr off`, `/ tw opp off` |
| Several extras | separate with commas: `/ mega2, opp1 brn` |
| Several KOs | names in the order the tool asks: `Primarina, Sneasler` |
| You can see their open team list | `sheet Sneasler: Close Combat, Dire Claw, Fake Out, Protect @ White Herb` |

Commands: `undo`, `state`, `help`, `win`, `loss`, `quit` (keeps the match).

**Save time: you have 45 seconds per turn.** Use `ok` and short move names. If you are late, play the move first and type the line afterwards.

**Common mistakes**
1. Mixing up left and right. Always use the sides as you see them on your screen.
2. Forgetting `mega1` or `mega2`.
3. Typing the HP of the Pokémon that left instead of the one that came in.
4. Typing `ok` when you played something else.
