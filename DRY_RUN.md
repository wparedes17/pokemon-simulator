# Dry run: practise a live match

> **Prefer clicking?** Run `python -m champs ui`, choose **Practice**, and follow the same match with buttons. You can skip sections 0 and 6: the UI makes its own practice copy.

A full practice match, start to finish, with no game open. It takes about 5 minutes.
You type the lines marked **Type**. The rest is real output from the tool.

Your suggestions and percentages will be a little different, because your battle model is trained on your replays.
That is normal: keep typing the lines below anyway.

## 0. Set up a practice folder

Run this from your `pokemon` folder. The practice uses a copy of your data, so **a fake win never trains your real model**.

```bash
mkdir -p dryrun
cp data/stats.json data/team.json data/battle_model.json dryrun/
export CHAMPS_DATA=dryrun
```

`CHAMPS_DATA` only affects this terminal window. Section 6 turns it off.

This example uses the first team: Meowscarada, Mimikyu, Cinderace, Golisopod-Mega, Primarina, Dragonite-Mega.

## 1. Team preview

**Type:**

```bash
python -m champs play --opp "Garchomp,Hippowdon,Salamence,Gholdengo,Mimikyu,Primarina"
```

```
>> BRING (lead first): Meowscarada, Golisopod-Mega, Primarina
   alternative: Dragonite-Mega, Meowscarada, Cinderace
Enter to accept, or type your three (lead first):
```

**Type** the three used in this example (in a real match, press Enter to accept):

```
Meowscarada, Golisopod, Primarina
```

Then it asks for their lead. **Type:** `Garchomp`

## 2. A normal turn

```
   ours:   *Meowscarada 100%, Golisopod-Mega 100%, Primarina 100%
   theirs: *Garchomp 100%    (3 left)
>> PLAY: Triple Axel
   next best: Flower Trick (-0.59), Knock Off (-0.71)
   they will: Outrage 29%, switch to Mimikyu 18%, Earthquake 14%, Stealth Rock 11%
What happened?
```

- `*` marks who is active.
- `PLAY` is our action. Do it in the game.
- `next best` shows how much worse the other options are.
- `they will` is the prediction.

After the turn, report it in this order:

```
our action / their action / our HP  their HP
```

They switched to Gholdengo, and Triple Axel took it to 67%. **Type:**

```
Triple Axel / switch Gholdengo / 100 67
```

HP is always a **percentage**, for whoever is active at the **end** of the turn. Here, 67 is Gholdengo's HP, not Garchomp's.

## 3. Typos and `undo`

The tool now says `PLAY: Knock Off`. Make a typo on purpose. **Type:** `Knock Of / - / 100 0`

```
!! Unknown move 'Knock Of'. Close: ['Knock Off', 'Lock-On']
```

Nothing was saved. Now enter a wrong HP value. **Type:** `Knock Off / - / 100 10`

The tool accepts it, because 10% is possible. To take it back, **type:** `undo`

Now the correct line. Gholdengo fainted before it could act, so its action is `-`. **Type:**

```
Knock Off / - / 100 0
```

## 4. KOs and Mega Evolution

```
Who do they send in?
```

**Type:** `Salamence`

The tool says `PLAY: Triple Axel`, but it misses. Salamence Mega Evolves and knocks out Meowscarada with Double-Edge. Recoil leaves it at 70%. **Type:**

```
Triple Axel / Double-Edge / 0 70 / opp mega
```

`opp mega` matters: without it, the tool decides that this Salamence is not a Mega.

```
>> SEND IN: Golisopod-Mega (+0.34), Primarina (-0.34)
Who do we send in?
```

**Type:** `Golisopod`

## 5. Close, resume and finish

If the terminal closes in the middle of a match, nothing is lost. Try it. **Type:** `quit`

```
Match kept. Continue with: python -m champs play
```

**Type:** `python -m champs play`

```
   ours:   Meowscarada 0%, *Golisopod-Mega 100%, Primarina 100%
   theirs: Garchomp 100%, Gholdengo 0%, *Salamence 70%    (2 left)
>> PLAY: Iron Head  (Mega Evolve)
```

`(Mega Evolve)` means: press the Mega button too. Now finish the match. **Type** one line at a time:

| Type | What happened |
|---|---|
| `Iron Head / Double-Edge / 34 0` | We took a hit, then knocked out Salamence |
| `Garchomp` | Their last Pokémon |
| `- / Earthquake / 0 100` | Garchomp was faster and knocked out Golisopod before it could act |
| `Primarina` | Our last Pokémon |
| `Moonblast / Earthquake / 36 0` | We survived and knocked out Garchomp |
| `win` | Saves the match and updates the modules |

```
Saved. Learned from 5 opponent decisions, the Pokemon you faced and the result.
```

**Type:** `python -m champs review`

```
Keep the team: 1 matches is too few to judge (minimum 10).
```

If you see this, the dry run worked.

## 6. Go back to your real data

```bash
unset CHAMPS_DATA
rm -r dryrun
```

**Do this before a real match.** Otherwise the match is saved in the practice folder. To check, `echo $CHAMPS_DATA` must print an empty line.

## Cheat sheet for a real match

| Situation | Type |
|---|---|
| Both attack | `Moonblast / Earthquake / 62 35` |
| We switch | `switch Primarina / Stealth Rock / 100 100` |
| They switch | `Flower Trick / switch Primarina / 100 48` |
| They did not act | `Pyro Ball / - / 80 0` |
| We did not act | `- / Earthquake / 0 100` |
| They Mega Evolved | add `/ opp mega` |
| We could Mega Evolve but did not | add `/ me nomega` |
| Status | add `/ opp brn` or `/ me par` (also `tox`, `slp`; `ok` = cured) |
| A stat change the tool does not show | add `/ opp atk+2` or `/ me spe-1` |
| Weather or hazards are wrong | add `/ wx sun`, `/ wx none`, `/ tspikes me 2`, `/ spikes opp 1`, `/ sub opp off` |
| Normal poison / bad poison (Toxic) | `/ opp psn` / `/ opp tox` |
| Several extras | separate with commas: `/ opp mega, opp brn` |
| Our U-turn | `U-turn / Earthquake / 70 80 / in Cinderace, out 100` (70 = Cinderace now, 100 = the one that left) |
| Their U-turn | `Moonblast / U-turn / 70 100 / opp in Heatran, opp out 45` (100 = Heatran now, 45 = the one that left) |
| Their Golisopod comes in, is hit and leaves again (Emergency Exit) | `Thunderbolt / switch Golisopod / 100 80 / opp in Heatran, opp out 38` |
| Their item shows, or an item is gone | add `/ opp item Leftovers`, `/ opp item none`, `/ me item none` |
| Both fainted | `Mimikyu / Latios` (ours / theirs) |

Swords Dance, Draco Meteor and similar moves change the stats automatically. Do not add those by hand.

Commands: `undo`, `state`, `help`, `win`, `loss`, `quit`.

**Common mistakes**
1. Typing HP as points. If the game shows 90/180, type `50`.
2. Typing the HP of the Pokémon that left, not the one that came in.
3. Forgetting `opp mega`.
4. Typing what the tool recommended instead of the move you really used.
