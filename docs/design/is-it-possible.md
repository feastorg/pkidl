# Is a hardware description language for circuit boards possible?

Written 2026-12-26. I want one of two things: the best way there is to do it, or good evidence that it cannot be done
and that the idea of a readable source for a board has to be thought out again from the problems it was to solve.
This says what is being asked, in what order, and what each answer would mean. Rules are written here before they are used.

## What "possible" means

A source that a person can read, that says what a board is and needs and why, and from which a board is made that one would
have manufactured, **with less work or fewer mistakes than without it**. That it can be done at all is not enough: it has to be worth having.

## What is known on 2026-12-26

| Claim | Tried | Result |
|---|---|---|
| A small change to a finished board is easier | Twice (`bench/README.md`) | Lost both times. The second disturbed no more than its rival, and took ten times as long |
| One source makes many boards, with nobody looking | Once (`one-source-many-boards.md`) | 17 of 43. Nine that I would have made |
| The same, with an agent that reads what failed and edits the source | Next, below | |
| A block is used again on boards it was not made for | No | |
| A board of a size where drawing is slow | No | |
| Fewer electrical mistakes with a source than without | No | |

## Two lines of work, side by side

**1. From the problems.** What goes wrong in the design of boards, what it costs, and who has it; what a readable source has done for
other things that are drawn, and where it failed; the best case that it cannot work for boards; what else would solve the same problems.
It is written up in `docs/survey/`, by people who are not asked to defend pkidl.

**2. From the evidence.** The claims above that have not been tried, one after another, each against a rival that has no source.

## The next trial: a source against a finished board

**The task.** A board is wanted in another shape, or by another maker. Six of the 43 targets of `one-source-many-boards.md`, drawn by
`random.Random(20261226).sample(sorted(targets), 6)`, whether or not they compiled before:

`esp12-breakout` C2, `usb2serial` S, `SparkFun` H2, `qrp-swr-meter` R, `motor-driver` S2, `solar-charger` C2.

Two of them had passed and four had not.

**Two arms**, one attempt each at each target, in the benchmark's containers, with its model, its limit of three hours and its rules for money:

- `source` has the board file, the compiler and its guide. It may change the source and compile again, as often as it likes. The board it
  hands in has to be what its source compiles to.
- `free` has the finished KiCad board in its old shape and KiCad's own tools, as in the benchmark. `qrp-swr-meter` has never been compiled, so there it has the
  parts and nets with nothing placed.

Both have the same page: what the board is for, the new outline and rules, the currents, and **a list of what must be so of it**, written from the circuit and the board's purpose by somebody
who takes part in neither arm. So neither arm knows anything of the board that the other has not been told.

**What counts.** For each pair, the first of these that tells them apart:

1. It works: the gates of the benchmark, with nothing thin.
2. The list: one misses fewer of its points. Each point is checked by a program where it can be, and otherwise by somebody who does not know whose board it is.
3. I put one before the other, not knowing whose it is.

One arm is better with five of the six or more. Two equal arms would come to that one time in nine for either side, so this is a strong hint and no proof. Time and tokens are told beside it
and decide nothing, but for this: an arm that is no better and takes more than three times as long has not earned its place.

A pilot is run first on a target that is not among the six, to find faults of the test. It counts for nothing.

**Settled on 2026-12-26, before any attempt.** The first draft of the lists had been tried on boards that the compiler had made, and some limits had been eased
where those boards missed them. So all of them were set again from the boards' needs alone, by data sheets, screws and
assembly, without sight of a board or a result (`bench/retarget.toml`). Lettering is two points a board at the most. `qrp-swr-meter`
has a layout that the language is known not to be able to say: it counts, and the result is told without it as well. The
pilot is `fan-H2`.

## When I would say no

As in `one-source-many-boards.md`: when each claim in the table has been tried honestly, more than once and with its commonest fault mended in between, and none has held. Or sooner, if
the first line of work finds a reason why it cannot, that the trials bear out.

And if one claim holds and the others do not, then the language is for that, and the rest of it goes.
