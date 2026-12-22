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
| In a revision | the finished board's KiCad files | the same | the same, and the `board.py` that built them |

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

## The boards

| Task | Board | Parts | Why |
|---|---|---|---|
| `usb-parallel` | `pcb-usb-ft245r-parallel-adapter` | 23 | signals, a USB pair, 500 mA |
| `motor-driver` | `bldc-gimbal-1d` | 30 | 1.5 A in, three phases, a part cooled by its pad |

No pkidl board file had been written for either. The currents are this benchmark's own,
and the brief gives them to every agent. A board pkidl cannot express yet, one of four
layers, is a failure of pkidl's and not a board to leave out. The pilot has none.

## The revisions

A revision is a finished board that has to change, by three kinds of change at once:

| Task | Connector | Part | Outline |
|---|---|---|---|
| `usb-parallel-revised` | P1, a type A plug, is a micro USB socket | U2 is added, ESD protection, with C6 | the left edge comes in 4 mm, and P1 with it |
| `motor-driver-revised` | P2, a pin header, is a screw terminal | C5 is a 100 µF can, and C12 is added | the right edge comes in 4 mm, and two mounting holes with it |

In `usb-parallel-revised` a current goes up as well, from 500 mA to 1.5 A. The first needs
less than the narrowest track the rules allow, 0.2 mm, and the second 0.31 mm.

The arms start from one layout: what `revisions/<task>/board.py` builds from the board's
old inputs, its pours filled by KiCad. It is built once and kept for every attempt, and has
to pass the gates of the board it is of. Every arm gets its KiCad files, and the `pkidl`
arm that `board.py` too. All get the new circuit, outline and footprints, and the same
changes in words. The others have no less of the design than KiCad's files hold. That the
source says more than they do is what is being tried.

So that `board.py` has to be in the language, or every arm would make the same change by
hand: it says `route()`, draws no track by coordinates, and puts at most one part in five at
a point, each with its reason beside it. A test holds it to that and to the counts kept with
the revision in `tasks.toml`.

A revision is said in `tasks.toml` as what it changes, and its inputs are made from that.
The changes, and the values of the parts in them, are this benchmark's own and no author's.
Four footprints are new to their board, each from a corpus board under the MIT licence:

| Footprint | From |
|---|---|
| `USB_Micro-B` | `UProgrammer-Hardware` |
| `SOT-23-6` | `a123-battery-integration` |
| `TerminalBlock_Pheonix_MPT-2.54mm_2pol`, `CP_Elec_6.3x7.7` | `OpenMPPT` |

## The score

**1. Gates.** A board that fails one scores nothing: the circuit, the outline, the holes
and the footprints as given; every part on the board; nothing unconnected; no DRC error
under the task's own rules, whatever the agent did to its copy of them. A footprint can
have an error by itself, a hole with no ring say. So many errors of each kind as the
board with nothing placed has are let be. A revision is held to its new inputs, and what is
let be is counted on its new parts laid apart, not on the board it started from.

**2. Measures**, which fail nothing: the neck of each current the brief states and the
width it needs, and in `thin` the ones that have less, track length, vias, split pours, warnings, tokens. The neck is measured
by pkidl's own code, on every board alike.

Of a revision, `score.json` has in `disturbed` what is otherwise than on the board it
started from:

- `moved`: each part that moved, turned or changed face, and how far. The parts the changes
  name and the holes are left out. A part that had to make room is counted, for both arms.
- `track` and `vias`: the share of the copper that is not what it was, and the same for each
  net. It is what went and what is new, over all there was and is: 0 is untouched, 1 is all
  drawn again. A track is the same where its line, layer and width are. Pours are not
  counted: KiCad fills them again around anything.
- `shift_mm`: where more than half the parts it compares went the same way by the same
  amount, the board was shifted and they did not move. The shift is said once, and parts and
  copper are compared from there. The outline is held to its place by a gate, so a shift is
  of what is on the board.

Of the `pkidl` arm, `board.py` is run again, in the container that scores, with no network:

- `language`: how many of its parts it puts at a point, how many tracks, vias and zones it
  draws by coordinates, and in `says` each kind of statement it makes, with what is said in
  it: `place.near`, `row`, `route`. The board it builds is read and not its text
  (`points.py`), so a pour that is a statement is no zone drawn. Where it builds none, it
  says why it was not counted.
- `rebuilt`: whether what it builds is the board that was handed in, by its parts, tracks,
  vias and zones. The prompt asks for that.

**3. Judgement.** I am shown the boards of a task as A, B and C and put them in the order I
would send them to fabrication, before the key or the results are opened. Two may be level.
A model judges the same views against the
reference (`judge.md`) by PCB Gym's weights. Where it and I disagree, it is the judge that
is in question.

A revision has no reference. The model sees the board it started from in its place, and the
changes.

The references are for judging against, and do not pass the gates: they were drawn to
other rules (`usb-parallel`'s has clearances of 0.175 mm).

## What counts as better

Written on 2026-12-22, before any revision was run. It is of revisions alone, by three
attempts at each of the two by each arm (`just bench revisions --runs 3`): six pairs of
`pkidl` with `advice`. A pair goes to one arm by the first of these that tells its boards
apart, and is a tie where none does:

1. One passes the gates with nothing `thin`, and the other does not.
2. I put one before the other, not knowing whose it is.
3. One has fewer parts in `moved`.

A pair the `pkidl` arm wins is a tie all the same where its `board.py` puts half its parts
or more at a point, draws half the board's tracks or more by coordinates, does not build the
board that was handed in, or could not be counted: that is a win for Python and not for the
language.

- **Better**: pkidl wins at least five pairs and loses none.
- **Worse**: it loses at least five and wins none.
- **The same**: anything else, whatever the averages look like.

`pkidl` with `free` is counted in the same way and reported beside it: it says what the
whole of it is worth, advice and all, and does not change the answer. Copper, minutes and
tokens are reported and decide nothing. Fewer than six pairs decide nothing either.

The `free` arm goes first, alone and once (`just bench revisions --arms free`). If it passes
both with nothing `thin` and next to nothing in `moved`, the revisions are too easy to tell
the arms apart, and are made harder before the others run. Its attempts then do not count.
If the rule turns out wrong, a new one is for the next attempts and not for these.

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
```

It needs `podman`, Claude Code and a Claude subscription. The first time, a browser asks to
approve the login (`claude setup-token`), and the token is kept as podman's secret
`board-bench-token`. The token is read from what that command shows, by Linux's `script`.
Anywhere else, or where that breaks, set `CLAUDE_CODE_OAUTH_TOKEN` to it. It has been written
for Linux on x86-64.

It runs on the plan and on nothing that is billed. It does not start where an API key is
set, nor an attempt where 90% of a window of the plan is used, and it stops an attempt as
soon as Claude Code says that it has gone on to extra usage. That last is a net, and can
come late: Claude Code says it once or twice in an attempt. The account's own setting is the
wall. Where extra usage is on, the benchmark says so and stops, unless it is run with
`--extra-usage-understood`.

The one command (`run.py`) builds the containers, tries each thing in them an attempt needs
(and that the internet is out of reach), runs the attempts one at a time with nobody to
answer them, scores each board and renders the boards of each task. What is done is not done
again: stopped, or out of usage, it carries on when it is run again. An attempt that was cut
short is kept and not counted. One that ended is never run again: where it could not be
scored, it is scored the next time.

`results.jsonl` has a row for each attempt that was scored: when, the commit (with a `+`
where the tree was not it), what ran, its place in the order, its time and tokens, its
score. Everything else is in `build/bench/`,
which is not tracked: what each agent wrote, its transcript, its `score.json`, the renders
with their key beside them, and `log.txt`. The board a revision starts from is kept there
too: after a change to its `board.py`, move `build/bench/` away.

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
