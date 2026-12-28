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

**A third arm, for question 2 below.** Added on 2026-12-26, before any attempt. `needs` has the same page and inputs, no board file and no old board, and
`source`'s solver, router, compile command and limits. It writes a list of needs, each true or false of a finished board whoever drew it. The list goes to the
solver as musts, and general rules that are the same for every board go as wishes. There is no way in it to say an arrangement for its own sake. The board it hands in has
to be what its list compiles to (`bench/README.md`).

Each pair of arms is judged by itself, by the three steps above, and one of the two is better with five of the six or more: `source` with `needs`, `needs` with
`free`, `source` with `free`.

| What comes of it | What it means |
|---|---|
| `source` is better than `needs` | A language of arrangement earns its place |
| `source` is the same as `needs`, or worse | Arrangement goes, and the needs stay |
| Neither is better than `free` | Compiling whole boards earns nothing on boards of this size, whichever of the two is ahead |

`source` starts from a file that was written for the old board, and `needs` from nothing: that is how each would be used, and it favours `source`.

## What the first line of work found, 2026-12-26

Five surveys, three essays that each argue one side, and two checks that tried to refute them (`docs/survey/`, `docs/design/arguments/`).

- **I know of no reason in principle that a board cannot be compiled.** The corpus boards ask for 2 to 14 % of their wiring room. Even the essay
  against does not say that it is impossible. It says that it is not worth having.
- **The dear problems are not in the drawing.** They are in facts that nobody wrote down, that disagree, or that were not checked: what a part needs, what mates with what, why
  a thing is as it is. The figures are thin, and no survey of what causes respins gives its sample.
- **Relations beat coordinates where that was tested.** In one controlled trial by others (nine models, 98 tasks, one solver for all) coordinates passed 23 %, requirements alone
  74 %, relations 91 %. The boards are synthetic, and nobody has repeated it.
- **The same circuit in another shape is rare in public projects**: 1 of 188 revisions, or 15 counted loosely. Circuitry shared with another
  board and laid out afresh is commoner, 34 of 81 related pairs. For companies nobody has counted.
- **Nine boards that a designer would accept was too kind.** Seven of the 17 that passed could be put to the lists written since. All seven miss points, and three of
  them were among the nine.

**Where the essays meet.** All three keep the same thing: what a board is for, what it needs, with reasons, written so that a program can hold the board to it. They part over what else there
should be. The one against says that arrangement in a source is either a crutch for a weak solver or tied to one outline. The one for gives up the whole board
as the unit, and says that the *block* is what should be compiled. The one from a blank sheet would write a page of purpose and compile nothing.

So there are three things to find out, and each could end one of them.

| | Question | Trial | It ends |
|---|---|---|---|
| 1 | Does writing down what a board is for find faults that would otherwise be made? | First revisions of boards whose faults are known, checked with such a page and without | The page, and most of the case for any source |
| 2 | Does a source of arrangement do better than the same needs as a list, with the same solver? | The six boards above, with a third way: the list and general rules, and no board file | The language of arrangement |
| 3 | Is a block that is written once better than one that is copied and mended? | One converter, on three boards picked after it is frozen | The compiler |

The bars for each are written here before it is run.

### Question 1: does writing it down find faults?

Set down on 2026-12-26, before any board was looked at.

**The boards.** Sixteen open boards from sixteen makers, 22 to 181 parts, each in a revision whose faults were found after it was made: 67 faults. By the
sorting of whoever collected them, 22 can be seen in the files alone, 21 need a part's datasheet, 20 need what the board is for or connects to, and 4 only a
measurement. Two small boards, `uart384` and `digits-carrier`, are for finding faults in the test, and do not count. That leaves 14 boards and 59 faults.

**Three ways,** the same reader, the same files (schematic, board, a list of nets and parts), the same leave to open datasheets and not to look for the board itself:

- *files*: nothing more.
- *checklist*: a general list for reviewing boards, the same for all. It is there in case any words at all would help.
- *page*: a page on what the board is for, what supplies it and in which states, what it mates with, what each part of it needs and why, what may be exceeded on purpose, and
  what is not known. It is written beforehand from the maker's own description and the parts, by somebody who has not seen the faults and is not looking for any.

Each reader hands in at most 20 findings, the surest first. Somebody who does not know which way a list came from holds the three against the known faults, and says of the other findings whether they are true, false,
or deliberate as far as can be told.

**What counts** is the known faults found, of 59.

- **Yes:** the page finds at least a fifth more than *files*, and at least a tenth more than the checklist, and does better than each on more boards than it does worse. Its false findings are no more than half as many again.
- **No:** it finds less than a tenth more than *files*, or no more than the checklist.
- **Between:** the whole is run once more with other readers, and both runs are added up.

The 20 faults that need purpose are told apart. A page that helps there and nowhere else has done what it is for.

**What it cannot show.** The page is written from what a maker published, and not by the designer, who knows more. Known faults are those somebody wrote down. The makers are mostly
hobbyists. And it says nothing of a page kept up over years.

**What came of it, 2026-12-26: yes** (`experiments/purpose/README.md`). Over two runs the page found 76 faults of 118, the checklist 68 and the files alone 61. The first run by itself
was in between.

- **Faults that can be seen in the files are found without any help**: 33 of 34. Nothing need be written down for those.
- **Faults that need what the board is for are missed without it**: 5 of 38 from the files alone, 10 with the checklist, 17 with the page.
- One reader with a page found more than two without.

So a source has this to say at the least: **what the drawing cannot tell.** What supplies the board in each state, what it mates with and how that is wired, what must be so, and what is not known. It need not say
again what is in the circuit or in a data sheet. This is not yet a language, and it compiles nothing. Questions 2 and 3 are about whether there is more to it than that.

## When I would say no

As in `one-source-many-boards.md`: when each claim in the table has been tried honestly, more than once and with its commonest fault mended in between, and none has held. Or sooner, if
the first line of work finds a reason why it cannot, that the trials bear out.

And if one claim holds and the others do not, then the language is for that, and the rest of it goes.
