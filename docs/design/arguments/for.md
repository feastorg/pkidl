# The case for a language that compiles boards

Written 2026-12-26. **[inference]** is my own step, **[measured]** my own count. I read the text of the four outside sources
linked here. Other figures are from the repository file named beside them.

## The position

It is possible, and worth having, as **a language of blocks and needs**. Copper is compiled from it a block at a time, onto
a board that exists and stays put. The same source checks the whole board, whoever drew it.

A source that owns the whole board, and makes it again for each change, has the trials against it. I drop it.

## What the trials rule out

| Trial | What it rules out |
|---|---|
| Small changes to a finished board, two losses (`bench/README.md`) | A source as the way to make a small edit: 79 minutes against 8, and no less disturbed |
| 17 of 43 new shapes, 9 acceptable (`one-source-many-boards.md`) | Compiling with nobody looking, by these sources and this compiler |
| 1 of 11 from new sources by another writer (same) | Any claim that others can write it as it is |
| 9 of 17 connected by five general rules; of eight looked at, one fit to make (`limits-of-compiling-boards.md`) | "Connected and clean" as the meaning of done |

The boards are few, most were tried once, and one person judged the pictures, so this does not prove it impossible. But nothing
here has yet shown a gain from pkidl.

## What survives

**1. I know of no barrier in principle.** The corpus boards ask for 2 to 14 % of their wiring room (`limits-of-compiling-boards.md`).

**2. Relations beat coordinates in the one controlled test I know.** [RAC][rac]: nine models, 98 tasks, one placer and router
for all. Coordinates passed 23.2 %, requirements alone 74.0 %, relations solved together 90.9 %. The same relations, untouched,
passed 411 of 459 layouts with a resized board or footprints. The best use of the old numbers passed 301.
*Against it:* the resized boards are synthetic, and the checks are partly of relations. Only layouts that had passed were
resized: from the start it is 58.5 % against 42.9 %.

**3. The missing facts seem few in kind.** Fifteen boards came out connected and were turned down. I sort the reasons into five:
which way a connector faces or lies; pitch between things that mate; what belongs together; room at a screw; width for a
current **[inference]**. The lists written for the next trial, before any attempt, agree in part: seven boards have 59 points, and 46 use
only nine kinds of check that recur on two boards or more (`bench/wanted.py`, **[measured]**).
*Against it:* one project wrote points and checks. Eleven points need a kind seen on one board only. "Belongs together" is hardly
in the lists. Heat, noise and assembly may lengthen them.

**4. The block is what gets laid out again.** In 34 of 81 pairs of related public boards, shared circuitry was laid out afresh in a
different whole: 22 of 37 projects, or 14 by a strict count. The same circuit in another shape was 1 revision in 188
(`reuse-and-variants.md`).

**5. The facts are worth writing even where nothing is compiled.** Values, pin orders and ratings cause many faults that rule checks
cannot see (`board-design-problems.md`).
*Against it:* being a source is not enough. A [board generated from Python][dead] came back dead, with two headers numbered in the
wrong order. Its source did not say what they mate with.

## The form

A sketch. None of it runs.

```text
block buck(vin, vout, gnd)
  path  vin > q_hi > coil > vout   6 A
  near  c_in, q_hi, q_lo   tight   why: the loop switches fast
  range vin 12..28 V               why: datasheet, page

board charger
  must  J103 opens over an edge
  must  J103 says "PANEL", J104 "BATT"    why: same plug
  room  up to 1.3 times the area, or four layers
  owner U7 and its copper: by hand
  not checked: emissions
```

- **It says** what each thing is for, needs with numbers, what mates with what, what is fixed and by whom, what may give way or
  be substituted, and why. A distance is a word unless a datasheet or a case gives the number.
- **It leaves out** coordinates, tracks, the maker's rules, and what a default does well. The readable topology of `compiler.md`
  goes, as something people write.
- **It is compiled to** copper for the blocks it owns, in a KiCad board; a check of every statement on the finished board; and a
  page for review, with a drawing, each need beside its measured value, and what nobody declared.
- **The old board is an input.** What a change does not name stays. Only a first draft is compiled whole.
- **Hand work is legal.** Corrections sit beside the source, by name, one set for each board.

### Who decides

| | Decides |
|---|---|
| Author | Needs, reasons, what may give way |
| Compiler | Everything unsaid, and it lists what it gave up |
| Maker | Track, gap, layers, as a separate input |
| Whoever draws by hand | Anything, if marked as theirs |
| Checker | Whether it holds. Whoever compiles cannot edit it |

The last row matters. In [PrimePCB][prime], 56 of 127 boards that passed rule and connection checks still failed, and 74.7 % of 178
hard failures had been declared passes by the programs that made them.

### Limits designers would accept

No survey found; **[inference]**.

- *Probably:* a board unlike their own; stated currents; a library of checked footprints; more area on a prototype. Twice the
  area took connected boards from 9 to 13 of 17.
- *Perhaps:* four layers. My rough stand-in gained one board of 17.
- *No:* a larger product case, lost hand edits, or no drawing. Shown a code interface, five of ten designers named the learning
  curve and four found code harder than a schematic ([Lin and others][lin]). The same paper says that reliable partial automation
  seems preferable to unreliable full automation, which favours blocks.

### For whom first

1. Whoever makes several related two-layer boards of tens of parts, with the same supply or processor, and already writes code.
   The gain starts with the second use.
2. Chip makers. Customers keep the arrangement of a reference layout and not its coordinates (73 projects, one chip,
   `reuse-and-variants.md`).
3. Programs that design boards, the only users RAC tested.

Not first: one board, fast memory, radio layout, or a full case.

## The claim that would sink it

> A block written once as relations, needs and reasons, and compiled into boards it was not written for, is accepted with less
> human work, and no more missed needs, than copying the finished block and mending it, with the same written list and checker.

If this is false, no copper should come from the source. What is left is a checked list beside a KiCad board. Worth
having, but no hardware description language. The claim has never been tried here.

**The weakest point** is the step from facts to copper. 26 of the 43 targets failed, 19 of them for want of a place, a finished
route or enough copper. More facts may mend none of those. I count on smaller pieces, offered room and a second try after a
named failure, and have not shown that they are enough.

## Tests, cheapest first

I chose the bars before any run.

1. **Can the facts be said beforehand?** Take first revisions with public errata, such as ATRI's 12. Someone who has not seen them writes
   the source from circuit, purpose and datasheets. Count the faults a statement would have caught, and the hours.
   *Under a third:* point 5 falls. Cost: reading and writing, no compiler.
2. **The six-board trial already settled** (`is-it-possible.md`). It tests new shapes, the rarer case, and does not count the writing
   of the source. *A loss* counts further against remaking whole boards. *A win* does not prove the block claim. Cost: 12 attempts of
   three hours at most, and a blind look.
3. **The block, which decides.** One converter and three host boards, picked after the block is frozen. One arm compiles it, the other
   copies the drawn block. Count hand corrections, missed needs and human minutes, writing included. *Better on one or none:* I
   have lost. *On two:* more hosts. *Better on all three:* a strong hint, and more blocks follow. Cost: six attempts, once the compiler can leave a
   host's copper alone, which pkidl could not (`bench/README.md`).

## What I could not get

- Any trial of people reviewing or revising a board from a source, against a drawing.
- Any company's figure for how often a block is laid out again.
- RAC's part counts, or a repeat of it by others.

## What the checks found

Two checks tried to refute the claims above, on 2026-12-26. The argument stands as it was written. These claims do not, or not whole:

- **79 minutes against 8.** The 79 minutes were of a tool for changes in words, and not of a board file. On that revision the pkidl
  board file took about 4 minutes. It was slower on the other three (39, 19 and 16 minutes against 7, 14 and 10) and disturbed more on all four, once each. The
  first "loss" was a calibration beside proofs that were no attempts. "Rules out" is too strong.
- **Nine acceptable.** Too many. Of the 17 that passed, seven could be put to the lists written later, and all seven miss points. Three of those were among the nine, so at
  most six stand. Four of the 43 were not new shapes.
- **1 of 11 from another writer.** Five of the ten failures are one board that the language cannot describe, whoever writes. Without it, 1 of 6. The
  boards differ too, so this does not measure the writer.
- **RAC (point 2).** The 301 is not the best use of the old numbers. It is the best of three ways, picked for each case with hindsight, and one of
  them solves with no numbers and no relations. Nobody was asked again for the changed board, so it does not show that kept relations beat handing the requirements over again.
- **Fifteen boards, five reasons (point 3).** They are 15 layouts of seven circuits, turned down by one person from pictures.
- **"Few in kind" (point 3).** 46 of 59 is right, and the conclusion does not follow. Eleven of the 20 kinds occur on one board only, and
  each new board added kinds. The lists came before the trial, but after the faults of the earlier boards were known.
- **"The block is what gets laid out again" (point 4).** 34 of 81 counts boards that share half their parts, wherever those are wired. No block was
  measured. Among pairs with a common origin it is second, 18 against 21 kept in place, though first by projects, 14 against 10.
- **56 of 127, and 74.7 %.** Both right. The 178 are 81 boards with altered protected parts, 41 that broke rules or connections, and the 56. All 50
  original public boards scored zero as well, on tasks altered from them. That the checker must be separate is my conclusion, and was not tested.
- **Partial automation.** The paper says its interviews "hint at this". It is about push-and-shove routing and schematic entry. That it favours blocks is my step.
- **Customers of a chip (For whom first).** The likeness is flattered: each board is scored by the best of eight ways to lay the reference over it, and each project by its
  best board. It does not show that chip makers would gain.
- **"Nothing here has yet shown a gain from pkidl".** True against KiCad files. Against the same solver told nothing of the board, the sources did better on
  their own outlines: ten of ten passed, where five rules connected seven of those circuits and none was fit to make. They were tuned for those boards, so it is no fair trial.
- **ATRI's 12 errata (test 1).** How many a statement would catch depends on the reader: between 2 and 5.
- **The claim that would sink it** is beyond telling: nobody has tried it. Against it for now, pkidl cannot leave a host's copper alone, and the count behind
  point 4 is weaker than I made it.

[rac]: https://arxiv.org/pdf/2610.20935
[prime]: https://arxiv.org/pdf/2612.31262
[dead]: https://tinycomputers.io/posts/how-a-pin-numbering-bug-killed-a-pcb.html
[lin]: https://people.eecs.berkeley.edu/~bjoern/papers/lin-beyond-chi2019.pdf
