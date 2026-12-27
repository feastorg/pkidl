# The agent benchmark

Does an agent lay out a better board with pkidl than without it, and change one better?
Agents get the same board to place and route, or the same finished board and the same list
of changes. One is given pkidl and a page on how to use it. The others are not told that it
exists.

It is made in the shape of [PCB Gym](https://pcbgym.diode.computer/) (Diode), whose
harness and boards I did not find published on 2026-12-22. A score here is not a PCB Gym
score.

## What is the same, and what is not

| | `free` | `advice` | `pkidl` |
|---|---|---|---|
| Model, effort, time | Claude Opus 5.6, high, 3 hours | the same | the same |
| Files | the board with nothing placed, its circuit, outline, footprints, rules, brief | the same | the same |
| Tools | KiCad 10.0.6, `pcbnew`, Python with numpy and shapely, Freerouting 2.5.0 | the same | the same |
| Advice | no | `advice.md`: how a board is laid out well | the same |
| pkidl | no | no | the library, `pkidl-guide.md`, and `prompt-pkidl.md` |
| In a revision | the finished board's KiCad files, and those of the same board updated | the same | the same, and the `board.py` and `layout.json` that built them |

Each arm has what the one before it has and one thing more. `pkidl` against `advice` is what
the language does. Without `advice`, a gain could be that of the advice in the guide. The
arms of a trial run in an order drawn at random, and the order is kept with the result.

All have Freerouting, since pkidl routes with it: without it for all, a difference could be
the router's. None has the internet, where the references are: the one host a container
reaches is the model's API. None has anyone's own instructions, skills or memory.

The `pkidl` arm is told to use the language: places by relation, tracks by the build's
router, and a point only for what something outside the board fixes, with the reason. In the
pilot it was not told, and wrote KiCad's coordinates in Python twice. It is fair because it
says how to work and nothing of what a good board is or of this one, and it takes ways of
working from that arm and none from the others, who may write a script of their own.

A fourth arm, `words`, is not in this row and runs only where it is named, on revisions. It has
what `free` has, no advice, and the tool of `experiments/topology/` for changes written in
words: a command `words` in a container of its own, its guide `writing.md`, and
`prompt-words.md`. In that container is what the tool runs on and nothing else of the
experiment or of this directory. The arm leaves its change file, `changes.change`, and the
finished board has to be what the tool makes of that file and `before.kicad_pcb`.

## The boards

| Task | Board | Parts | Why |
|---|---|---|---|
| `usb-parallel` | `pcb-usb-ft245r-parallel-adapter` | 23 | signals, a USB pair, 500 mA |
| `motor-driver` | `bldc-gimbal-1d` | 30 | 1.5 A in, three phases, a part cooled by its pad |
| `usb-serial-card` | `NRC2016_usb_sio` | 26 | mostly signals, through-hole, a 40-pin bus |
| `solar-charger` | `OpenMPPT` | 42 | a charging current that takes a pour and not a track |

No pkidl board file had been written for any of them. `docs/design/board-files.md` has a
sketch of one for OpenMPPT from the start of the project, which was never built. The
currents are this benchmark's own, and the brief gives them to every agent, with the width
each needs. A board pkidl cannot express yet, one of four layers, is a failure of pkidl's
and not a board to leave out. There is none of those yet. All four are under the MIT
licence.

## The revisions

A revision is a finished board that has to change, by three kinds of change at once:

| Task | Connector | Part | Outline |
|---|---|---|---|
| `usb-parallel-revised` | P1, a type A plug, is a micro USB socket | U2 is added, ESD protection, with C6 | the left edge comes in 4 mm, and P1 with it |
| `motor-driver-revised` | P2, a pin header, is a screw terminal | C5 is a 100 µF can, and C12 is added | the right edge comes in 4 mm, and two mounting holes with it |
| `usb-serial-card-revised` | CON1, two pins to a cable, is a micro USB socket at the other edge | Y1 is a crystal on the surface, longer and lower | the top edge comes in 2 mm |
| `solar-charger-revised` | J101, a screw terminal, is a 4-pin header with two signals more | C117, a can, and C118 are added to the input | the right edge comes in 4 mm, and J101 with it |

In `usb-parallel-revised` a current goes up as well, from 500 mA to 1.5 A. The first needs
less than the narrowest track the rules allow, 0.2 mm, and the second 0.31 mm.

**What each arm starts from.** `revisions/<task>/board.py` lays out the board from its old
inputs, KiCad fills its pours, and it has to pass the gates of the board it is of with nothing
`thin`: a fault it had would be every arm's to mend. It is built once for a batch. Every arm is given that board as `before.kicad_pcb`, and as
`start.kicad_pcb` the same board as KiCad's update from a changed circuit leaves it: what
did not change in place, tracks too, a part that changed at the place of the old one, the new
parts beside the board, and the new outline. That is what an engineer has in front of them,
and nobody has to turn JSON into footprints to begin. The rules the build wrote go with both.
All get the new circuit, outline and footprints as data, and the same changes in words. The
`pkidl` arm has `board.py` as well, and the `layout.json` beside it where there is one, the
library's own record of where the parts were. The others have no less of the design than
KiCad's files hold. That the source says more than they do is what is being tried.

**`board.py` has to be in the language**, or every arm would make the same change by hand: it
says `route()`, draws no track by coordinates, and puts at most one part in five at a point,
each with its reason beside it. A test holds it to that and to the counts kept with the
revision in `tasks.toml`. All four are written before any arm is run, the calibration
included, and `run.py` runs nothing until they are there. If one cannot be written in
relations, that is a finding, it is recorded here, and the board is not changed for another.

A revision is said in `tasks.toml` as what it changes, and its inputs are made from that.
The changes, and the values of the parts in them, are this benchmark's own and no author's.
The footprints that are new to a board are each from a corpus board under the MIT licence:

| Footprint | From |
|---|---|
| `USB_Micro-B`, `Crystal_HC49-SD_SMD` | `UProgrammer-Hardware` |
| `SOT-23-6`, `Pin_Header_Straight_1x04` | `a123-battery-integration` |
| `TerminalBlock_Pheonix_MPT-2.54mm_2pol`, `CP_Elec_6.3x7.7` | `OpenMPPT` |

## Boards for another target

The trial of `docs/design/is-it-possible.md`: a board is wanted in another shape, or by another maker.
One arm has the finished board, one has its source and a compiler, and one has the same compiler and
writes down what the board needs. What counts is written there, for each pair of arms. `retarget.toml` has the six tasks that were drawn, and a pilot.

| | `free` | `source` | `needs` |
|---|---|---|---|
| The page | what the board is for, what is wanted now, the list of what must be so, the rules, the currents | the same, word for word | the same, word for word |
| Inputs | the circuit, the new outline and holes, the footprints | the same | the same |
| The board | finished, as its source compiles to for the board it was, and that with the new outline drawn. For `qrp-swr-meter-R`, whose source does not compile, the parts with nothing placed | its source, `experiments/floorplan/sources/`, and no board | neither, and it is told so |
| Tools | as above | the same, and `compile` with its guide, `source-guide.md`, and `prompt-source.md` | the same, and `compile` with `needs-guide.md` and `prompt-needs.md` |
| Hands in | the board | the board and `board.py`, which has to compile to it | the board and `needs.toml`, which has to compile to it |

- **The targets** are made by `held_back.py`'s own functions (`targets.py`). A coarser maker is in no
  input but in the source, so there the two numbers of its `rules()` are the new ones.
- **The pilot** is `fan-H2`, which none of the six is of. Of the 43 targets it is in the middle: its
  84.6 s to compile are the median, and it passed every gate and was no board to use, with a part under
  the head of a screw. It counts for nothing.
- **`compile`** (`compiler.py`) is the floorplan solver, pkidl's build and the next floorplan where the
  router cannot finish one, as `experiments/floorplan` runs them, for 15 minutes at the most. It fills and
  checks the board by KiCad and says what was given up and what is wrong. KiCad is there while it
  routes too, which it was not in the experiment.
- **`needs.toml`** is made of statements that are true or false of a finished board whoever drew it: what
  opens over an edge, what mates with what, what is within so far of what, how far things are apart, what
  room is kept, what is on a face or one way up, room for screws, vias that take heat, currents, pours and
  names. Each but the last three has to say why. It has no word for "left of", "between", "after", a row
  for its looks, or a point. The solver takes them as musts, but for the room for names, which is a wish.
- **The general rules** are what the solver takes as wishes for what the list leaves open
  (`experiments/floorplan/needs.py`, and in the arm's guide in words). They look at references, values,
  footprints, the circuit and the currents, and are the same for every board.
- **One solver.** `compile` of the two arms is one program on one solver and router, with the same limits, tries and messages.
  Each container has its own form alone and refuses the other's. Where the solver had no must for a kind
  of need, both arms got it (`experiments/floorplan/kinds.py`), in the same words in both guides.
- **The same board again.** The search repeats to the byte, and the router nearly always does. The clock does not: it
  decides how many floorplans are tried. `finished.compiled.json` has which of the best so far was
  kept. The scorer compiles the source or the list again up to that one, with the task's own inputs, and
  `rebuilt` says whether it is the board that was handed in. Of a list, `needs` has how many there are of
  each kind. On 2026-12-26 Freerouting gave two results of one
  input, on `rxadc`, which it could not finish. So where `rebuilt` finds the parts in place and other
  tracks, that alone is no sign that a board was edited.
- **The list** has 7 to 10 points a board. `wanted.py` checks those marked `by = "program"`, on every
  board KiCad can read, and `score.json` has why each is missed. A row has `list`, with `null` for a point
  that is for an eye, and `missed`.
- **For an eye.** The pictures of a task have `look.md`, with those points to be answered for A, B and C
  before the key or the results are opened, and drawings of the print with the parts. The board it was
  is not among them: only one arm had it, and a board like it would say whose it is.

```sh
just bench fan-H2 --arms source,needs,free --batch pilot         # the pilot
just bench retarget --arms source,needs,free --batch retarget    # the six, by all three
```

## The score

**1. Gates.** A board that fails one scores nothing: the circuit, the outline, the holes
and the footprints as given; every part on the board; nothing unconnected; no DRC error
under the task's own rules, whatever the agent did to its copy of them. A footprint can
have an error by itself, a hole with no ring say. So many errors of each kind as the
board with nothing placed has are let be. A revision is held to its new inputs, and what is
let be is counted on its new parts laid apart, not on the board it started from.

**2. Measures**, which fail nothing: the neck of each current the brief states and the
width it needs, and in `thin` the ones that have less, track length, vias, split pours,
warnings, tokens. The neck is the least copper there is to cut to part the two ends, through
tracks, pours and vias, a via by the length round its hole. It is measured by pkidl's own
code, on every board alike. What a current needs is by 1 oz copper that may be 20 °C over the
board, and every arm is told so, with the widths.

Of a revision, `score.json` has in `disturbed` what is otherwise than on the board it
started from:

- `moved`: each part that moved, turned or changed face, and how far. The parts the changes
  name and the holes are left out. A part that had to make room is counted, for every arm.
- `track` and `vias`: the share of the copper that is not what it was, and the same for each
  net. It is what went and what is new, over all there was and is: 0 is untouched, 1 is all
  drawn again. A track is the same where its line, layer and width are. Pours are not
  counted: KiCad fills them again around anything.
- `shift_mm`: where more than half the parts it compares went the same way by the same
  amount, the board was shifted and they did not move. The shift is said once, and parts and
  copper are compared from there. The outline is held to its place by a gate, so a shift is
  of what is on the board.

Of the `pkidl` arm, `board.py` is run again, in the container that scores, with no network:

- `language`: how many of its parts it puts at a point, how many it pins on an edge
  (`against=` with `along=`, which is a point by another name and is counted by itself), how
  many tracks, vias and zones it draws by coordinates, and in `says` each kind of statement
  it makes, with what is said in it: `place.near`, `row`, `stitch`, `label`, `route`, and
  `layout` where it starts from the layout of its last build. The board it builds is read and
  not its text (`points.py`), so a pour that is a statement is no zone drawn. Where it builds
  none, it says why it was not counted. The starting boards pin 0, 5, 6 and 7 of their 21,
  30, 42 and 26 parts so, and put none at a point.
- `rebuilt`: whether what it builds is the board that was handed in, by its parts, tracks,
  vias and zones. The prompt asks for that. It is built in a copy of the attempt's
  directory, so from the `layout.json` its last build left.

Of the `words` arm, the tool is run again on its change file and on the board the revision
started from, and `rebuilt` says in the same way whether that is the board that was handed in,
or why the tool makes none.

**3. Judgement.** I am shown the boards of a task as A, B and C and put them in the order I
would send them to fabrication, before the key or the results are opened. Two may be level.
Of a revision I am shown the board before it and the changes as well. A model judges the
same views against the reference, or for a revision against the board before it
(`judge.md`), by PCB Gym's weights. Where it and I disagree, it is the judge that is in
question.

The references are for judging against, and do not pass the gates: they were drawn to
other rules (`usb-parallel`'s has clearances of 0.175 mm).

## What counts as better

Written on 2026-12-22, before any revision was run. It is of revisions alone, by three
trials of each of the four by each arm (`just bench revisions --runs 3`): twelve pairs of
`pkidl` with `advice`. A pair goes to one arm by the first of these that tells its boards
apart, and is a tie where none does:

1. **It works.** One passes the gates with nothing `thin`, and the other does not.
2. **It leaves alone what was right.** One has at least two fewer parts in `moved`. Where they
   are within one, one has a share of `track` disturbed that is lower by 0.15 or more.
3. **It is the better board.** I put one before the other, not knowing whose it is.

The margins are there so that a pair is not decided by next to nothing. One part more can be
one part that made room on one side of a change and not on the other, and two is the least
that is more than that. A router lays a net another way for no reason that matters: two
nets of average length are 0.04 to 0.11 of the track of the four references, and 0.15 is more
than two. How much two runs of one arm differ is not known yet, so both are my judgement.

A pair the `pkidl` arm wins is a tie all the same where its `board.py` puts half its parts
or more at a point, draws half the board's tracks or more by coordinates, does not build the
board that was handed in, or could not be counted: that is a win for Python and not for the
language.

- **Better**: pkidl wins at least ten of the twelve. A tie is not a win.
- **Worse**: `advice` wins at least ten of the twelve.
- **The same**: anything else, whatever the averages look like.

It is a strict rule and a blunt one. Two arms that are equal, each pair a coin's throw, come
out as better 1.9 % of the time. An arm that truly wins 80 % of its pairs comes out as better
only 56 % of the time, so "the same" does not show that there is no difference. Both figures
take the pairs to be independent, and they are not quite: three trials on one board are not
three boards. The result is given by board too, and one that comes from a single board is
said to.

`pkidl` with `free` is counted in the same way and reported beside it: it says what the
whole of it is worth, advice and all, and does not change the answer. Copper, minutes and
tokens are reported and decide nothing. Fewer than twelve pairs decide nothing either.
Attempts that were voided are reported by arm, with the reason.

The `free` arm goes first, alone and once, in a batch of its own
(`just bench revisions --arms free --batch calibration`). It is to see whether the revisions
are hard enough, and its attempts are never among the twelve pairs: it may run before the
library is done, and what is done to the library after it could be shaped by what it showed.
What that was is written here. The twelve pairs are of another batch, all arms, `free` among
them, on starting boards built by the one commit the library is frozen at. A revision is
too easy to tell the arms apart where it passes with nothing `thin`, at most one part in
`moved` and less than 0.15 of the track disturbed: nothing could then beat it by the margins
above. Such a revision is made harder before the others run, and all of them run again in a
new batch. If the rule turns out wrong, a new one is for the next attempts and not for these.

## What it does not show

- The boards are public, and so are the authors' layouts of them. A model may have seen
  them. The revisions are not public elsewhere.
- An agent can read the token it runs on. The proxy lets it reach the model's API and
  nothing else, so it could use the token there and not send it elsewhere.
- The gates on the circuit, the outline and the footprints read a board with pkidl's own
  reader, and so do the measures. The design rules and the connections are KiCad's word.

## Running it

```sh
just bench                          # every task by every arm
just bench revisions --arms free    # some of them
just bench --runs 3                 # three attempts at each
just bench usb-parallel-revised --arms words --batch words
```

It needs `podman`, Claude Code and a Claude subscription. The first time, a browser asks to
approve the login (`claude setup-token`), and the token is kept as podman's secret
`board-bench-token`. The token is read from what that command shows, by Linux's `script`.
Anywhere else, or where that breaks, set `CLAUDE_CODE_OAUTH_TOKEN` to it. It has been written
for Linux on x86-64.

It runs on the plan and on nothing that is billed. It does not start where an API key is
set, nor an attempt where 98% of a window of the plan is used, and it stops an attempt as
soon as Claude Code says that it has gone on to extra usage. That last is a net, and can
come late: Claude Code says it once or twice in an attempt. The account's own setting is the
wall. Where extra usage is on, the benchmark says so and stops, unless it is run with
`--extra-usage-understood`.

The one command (`run.py`) builds the containers, tries each thing in them an attempt needs
(and that the internet is out of reach), runs the attempts one at a time with nobody to
answer them, scores each board and renders the boards of each task. What is done is not done
again: stopped, or out of usage, it carries on when it is run again. An attempt that ended is
never run again: where it could not be scored, it is scored the next time.

**What does not count.** An attempt that the plan's limit, the API, the network or the
container cut short is kept, voided and run again: `usage`, `service`, `container`, or
`stopped` where the benchmark was. One whose agent ended in an error of its own is not: it
counts, as a board that fails. Claude Code's events tell the two apart, as far as they go:
an agent that ended its own process counts as its own error, and one that was killed for
want of memory is taken for the same. Each run ends by saying, for each arm, how many
counted, how many did not and why.

**Batches.** All the attempts of a batch are made from the same things. Each has a
fingerprint of the files it was handed, prompt and layout among them, of its container and
of the model and its limits. Where what is there now would give another, it says so and
stops. `just bench revisions --batch 2` starts another, and leaves the first as it is. The
pkidl container has the library in it, so a change to pkidl is a new batch.

What scores has a fingerprint of its own, of `bench.py`, `points.py`, what `tasks.toml` says
of the task and the container. It is kept with each score, as `scorer` in its row. Where it
has changed, everything in the batch that ended is scored again, which needs no agent.

`results.jsonl` has a row for each attempt: when, the commit (with a `+` where the tree was
not it), the batch, what ran, its place in the order, its time and tokens, and its score, or
`void` and why. Everything else is in `build/bench/<batch>/`, which is not tracked: what each
agent wrote, its transcript, its `score.json`, the renders with their key beside them, and
`log.txt`.

## The pilot, 2026-12-22

One attempt at each board by each agent. All four boards passed every gate.

Their rows are the first four of `results.jsonl`. They ran with two arms, the `free` one
first, before the harness was committed as `ce67857`, and `prompt-pkidl.md` did not yet say
to use the language.

It is no evidence for pkidl's language or against it, since the language was not used. In
both `pkidl` attempts every part is `at=` a point and every track is drawn by its
coordinates, in 257 and 336 lines. No `near=`, `against=`, `row` or `decouple` was
written, and neither arm ran the router. The guide offered points and tracks beside the
language and did not say which to use. What the attempts went round pkidl for:

- the router, to keep the ground plane whole (#46);
- the edge of the board, which two connectors reach past (#34);
- references and labels where they can be read, by functions pkidl does not publish (#26);
- vias that join two ground pours, by the same.

The boards are too small to tell the arms apart, and laying a board out once is not what
a source file is best at. The revisions are for that, and have not been run.

## The calibration, 2026-12-22

The `free` arm alone, once on each revision, in the batch `calibration` at `33656ac`. It is no
part of the twelve pairs. Beside it is what one agent each did with pkidl, by its guide, to
prove that the revisions can be done. Those were not attempts of the benchmark: they ran
outside its containers, were told to stop at the first board that passes, and one agent did
three of them. They were given the same page an arm is (`prompt-revision.md`), which says to
leave as it is what the changes do not touch, and were not told to try again for less
disturbed, so a real attempt might have come out somewhat better. All eight boards pass every
gate with nothing `thin`.

| Revision | | Parts in `moved` | Track disturbed | Vias disturbed | Minutes, about |
|---|---|---|---|---|---|
| `usb-parallel-revised` | `free` | 4 of 20 | 0.22 | 0.18 | 8 |
| | pkidl, proof | 6 of 20 | 0.59 | 0.49 | 4 |
| `motor-driver-revised` | `free` | 8 of 28 | 0.10 | 0.18 | 7 |
| | pkidl, proof | 8 of 28 | 0.81 | 0.89 | 39 |
| `usb-serial-card-revised` | `free` | 12 of 24 | 0.41 | 0.35 | 14 |
| | pkidl, proof | 17 of 24 | 0.96 | 0.97 | 19 |
| `solar-charger-revised` | `free` | 0 of 41 | 0.14 | 0.08 | 10 |
| | pkidl, proof | 0 of 41 | 0.72 | 0.56 | 16 |

By the second step of the rule each of the four would go to `free`. An agent that has only
the KiCad files leaves more of a finished board alone than one that works through pkidl as it
is at `d9e7eef`. The claim that a board is easier to change with pkidl than without is not
borne out. Four boards, once each, are not the comparison above, but nothing in them points the
other way, and the library's side of it is known (#161): it routes nearly all of a board
again where it cannot route round what it kept.

By the rule for the calibration `solar-charger-revised` is too easy: nothing moved, and 0.14.

## One revision again, by its topology

Written on 2026-12-23, before it was run and before the tool for it was finished. The experiment
in `docs/design/topology-experiment.md` has passed, on changes smaller than these. This asks
whether what it made is any better at a change that counts.

One attempt at `usb-parallel-revised`, by an arm that has the board, the page every arm is given,
and the tool for changes in words with its guide (`experiments/topology/writing.md`). It is set
against the `free` attempt of the calibration: 4 parts moved, and 0.22 of the track.

- **By the rule above.** It has to pass the gates with nothing `thin`. It then wins with at most
  two parts in `moved`, or with three to five and at most 0.07 of the track disturbed. With six or
  more it loses, and so it does with four or five and 0.37 or more. What is left I judge, not
  knowing whose board is whose.
- **It counts, whatever it comes to.** It is run again only if the machine failed and not the
  tool, and that is written here.
- **Whoever works on the tool** does not see the revision until then.
  One thing came of reading it all the same. When this arm was added, on 2026-12-23, I read the
  revision and found that the tool could not place a part by an edge of the board, or let it
  stand over one. That is now added, for any part and any edge, by one who had not read it.
- **What follows.** If it wins, `pkidl check` is next. If it does not, nothing more is built until
  it is known why.

One attempt against one attempt shows no more than that. It decides what is built next, and is
not the comparison of twelve pairs.

### What came of it, 2026-12-23

**It lost.** The board does not pass the gates: its outline is the old one. By the rule that ends it.

| `usb-parallel-revised` | Gates | Parts in `moved` | Track disturbed | Vias disturbed | Minutes | Tokens written |
|---|---|---|---|---|---|---|
| `free`, calibration | pass | 4 of 20 | 0.22 | 0.18 | 8 | 48,000 |
| `words` | **the outline** | 4 of 20 | 0.25 | 0.12 | **79** | 96,000 |
| pkidl at `d9e7eef`, proof | pass | 6 of 20 | 0.59 | 0.49 | 4 | |

- **Why the gate was failed.** The tool moves an edge with that half of the outline, and here only the edge moves. That it
  could say no other outline had been written down before the run, and I did not see that the revision asks for one.
  The attempt said plainly that its board was not to be made, and left a second with the outline put right by hand,
  which is not the tool's and does not count.
- **It would not have won with the outline.** 4 parts and 0.25 is no better than 4 and 0.22, and would have gone to my judgement. The two
  boards are much alike: the same four parts moved, to nearly the same places.
- **It took ten times as long.** `put` hung on a `must flow`, and crashed once. In 25 of 112 calls the attempt opened the tool's
  source to find out why.
- **What it wrote is not what the words are for.** `must near U1.15 within 4.9 mm at least 4.55 mm`, `must moved 0.88 mm left 3.55 mm
  up`: it knew where it wanted each part, and had to work out the words that would make the tool put it there.
  Those are coordinates by another name.

So with topology between what is meant and the copper, a change disturbs far less than it did with pkidl
before, and no less than with an agent that has the KiCad file alone, who is much quicker. One attempt, on one small board.

## The pilot of the retarget trial, 2026-12-26

`fan-H2`, by each of the three arms once. It counts for nothing: it was to find faults in the test.

| | Gates | Points checked by program | Minutes | Tokens written |
|---|---|---|---|---|
| `free` | pass | 8 of 8 | 13 | 75,000 |
| `source` | pass | 8 of 8 | 67 | 41,000 |
| `needs` | pass | 8 of 8 | 86 | 31,000 |

- **One fault, mended.** `rebuilt` said that both compiled boards were not the ones handed in. They were: their mounting holes all have the
  name `REF**`, and KiCad had saved them in another order.
- **The points told nobody apart.** Each arm wrote itself a check of them and saw to it that they hold. If the six go the same way, it comes down to
  the blind look at the pictures, and to the time. The points stay as they are.

