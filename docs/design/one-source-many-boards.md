# One source, many boards

Written 2026-12-26, before any of it was run. **Status: agreed as the next thing to be tried.**

## The question

A hardware description language earns its place by being compiled: the same source, for another target,
without being written again. `bench/README.md` has tried pkidl at small changes to a finished board,
where it lost, twice. That is the case that suits a language least. This is the case that suits it best,
and it has never been tried.

**Does a board file that compiles for one board compile, unchanged, for others?**

pkidl as it is in `src/` is what is tried. It compiles board files now, with its own placement and
Freerouting. The compiler of `compiler.md` has not started from a source yet. What fails here is what that has to do
better, and what does not fail need not be built.

## The sources

Every board file in `corpus/` and `bench/revisions/` that compiles today for its own board, with no kept layout.
One that does not is told, and left out.

## The targets

By rule, the same for every source, so that none is chosen for being easy or hard:

| | Target | What changes |
|---|---|---|
| **W** | Wider | Width by 1.25, height by 0.8. The area is the same |
| **H** | Higher | Width by 0.8, height by 1.25 |
| **S** | Smaller | Both by 0.95 |
| **C** | A corner off | A square of a fifth of the shorter side is cut from the corner that holds the fewest of the board's holes, the lower right of equals |
| **R** | A coarser maker | Track and clearance each a quarter more than the source asks |
| **P** | Smaller passives | Each 0805 resistor and capacitor becomes 0603, and each 1206 becomes 0805 |

What is fixed from outside goes with the nearest corner of the outline, or with the middle of an edge if it is nearer to that. Only
the target changes: outline, holes, rules, footprints. **Not a line of what the source says about the board is touched.** A number in a source
that only suits its own outline is then a fault of the source or of the language, and that is a finding.

A target that no layout could meet, bodies that do not fit in the area or a hole on a hole, is named before it is compiled, with the
reason, and left out.

## What counts

A target has passed when KiCad finds no error that the footprints do not have by themselves, nothing is unconnected, the circuit is the
source's, and each stated current has its copper. The first compile counts, with no second try and no line changed.

- **Four of five targets pass, or more:** the claim holds for boards like these. Then the same is asked of an agent with KiCad files alone,
  for time and for what it gets wrong.
- **Fewer than half:** these sources describe one board each, as a drawing does. What failed says why.
- **Between:** what failed is sorted by its cause, and the commonest is mended first.

Each failure is put down to one of: the source has a number for its own outline; placement found nothing; placement found something poor; the
router could not finish; the copper for a current; a fault in pkidl.

These are small boards of two layers, and their sources were written for pkidl by those who knew it.

## When I would say it cannot be done

One test does not show that. I would say it only if all of these had failed, each tried honestly and more than once: one source to many
boards; a block used again on boards it was not made for; a board from its source alone, against an agent, on boards of a size where drawing is slow;
and electrical mistakes, with the source and without it.

## What came of it, 2026-12-26

**13 of 49 targets passed, 27 %.** By the rule above these sources describe one board each. All ten compile for their own
(`experiments/retarget/README.md`).

| Target | W | H | S | C | R | P |
|---|---|---|---|---|---|---|
| Passed | 2 of 9 | 1 of 9 | 1 of 9 | 1 of 9 | 4 of 9 | 4 of 4 |

- **28 of the 36 that failed were refused before anything was routed.** Fifteen for a number in the source that suits one
  outline, twelve because placement found nothing, one for a fault in pkidl. Several of those have a place: a switch only had to slide along its
  edge, and pkidl does not try that.
- Six were not finished by the router, one was short of copper for its current, two are faults in pkidl.
- Another size of part, which leaves the outline alone, passed each time.

So it is level 2 that is missing, as `compiler.md` has it: a floorplan that is searched and not only checked, and a source whose
wishes may give way. It says nothing yet against the claim itself.

## The second try

**What is built.** A floorplan solver, in place of putting parts down one at a time: relations as graphs, a search over sides and places,
and the strengths of `source-language.md`. What a source says of arrangement is *prefer*, its numbers too. What it needs is *must*: the
distance of a capacitor from its pin, a current, a grid that something outside fixes, a connector's edge and that it faces out. A source may
be gone over **once** to mark its musts, before any target is tried. Nothing else in it changes. The router stays as it is.

**What it is tried on.** The 49 targets above have been seen, and are for building with. What counts is on others, made by the same
program when the solver is finished and not before:

- every source: width and height by 1.4 and 0.72, and by 0.72 and 1.4; both by 0.9; a quarter of the shorter side off the corner that holds the *second* fewest holes;
- **three new sources**, for boards of the corpus that have none, by somebody who has the guide to the language and has not seen the solver or the targets, and
  the six targets of each.

Targets that no layout could meet are named beforehand, as before.

**What counts** is as before, with the same bars, four of five and a half, and two things more. Every wish given up is counted and told. And a board
fails that gives up a *must*, however clean it is.

### Practice, 2026-12-26

On the 49 that were for building with, **28 pass, 57 %**, where 13 did (`experiments/floorplan/README.md`). They were run more than once
as the solver was changed, and the compile now builds the next floorplan if the router cannot finish one; with the first
alone it is 22. No figure here counts for the claim.

One mark was added when I went over them, before anything held back was made: the headers of `esp12-breakout` have to stand along
opposite edges. Without it one board that passed had them at right angles, and would not go into a breadboard. Its source said so in a comment only.

**The three new sources** are to be for the boards of the corpus that have none, that no source above was made from, and that have the
fewest parts: `usb2serial-CH340G` (20), `qrp_swr_meter` (21) and `rxadc_14` (35).

**The time limit** is 15 minutes a target, four at once, as in practice.

**How the three count**, set down before anything held back was made. `usb2serial` compiles for its own board. `rxadc` compiles, and KiCad finds a
via joined to nothing and a pad with too few spokes. `qrp-swr-meter` does not compile: its meter stands on posts with parts beneath it, and
pkidl takes a part with holes to fill both faces. That is a thing a real board has and the language cannot say, so **its targets count as failed**
and are not left out. The figure without it is given beside.

### What came of it, 2026-12-26

**17 of 43 passed, 40 %. That is fewer than half, so the claim does not hold yet** (`experiments/floorplan/README.md`).

| | Passed |
|---|---|
| All | 17 of 43, 40 % |
| The ten old sources | 16 of 32 |
| The three new ones | **1 of 11** |
| Of all, those that a designer would accept, by one reading of the pictures | **9 of 43** |

Fifteen targets were left out beforehand. Nine of them are ruled out by what their own sources say must hold; counted as failed, as in practice, it is
17 of 52.

- **Practice flattered it.** 57 % on the boards it was built with, 40 % on others, and one in eleven on sources written by somebody else.
- **There is no one cause.** No place found, 8; the router, 8; a thing that the language cannot say, 5; copper for a current, 3; faults in pkidl, 2.
- **A board can pass and be of no use.** Eight of the 17 are not what a designer wants, and mostly for something that the source says in a comment or not
  at all: headers that lie *along* an edge, two digits that belong together, screws that need room. The breadboard headers
  went wrong again after I had marked them, for my mark held the edge and not the direction.
- No must was given up, and nothing was changed after the targets were made.

This is the first of the four things that would all have to fail, and it has failed once.
