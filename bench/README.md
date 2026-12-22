# The agent benchmark

Does an agent lay out a better board with pkidl than without it? Two agents get the same
board to place and route. One is given pkidl and a page on how to use it. The other is
given neither, and is not told that pkidl exists.

It is made in the shape of [PCB Gym](https://pcbgym.diode.computer/) (Diode), whose
harness and boards I did not find published on 2026-12-22. A score here is not a PCB Gym
score.

## What is the same, and what is not

| | `free` | `pkidl` |
|---|---|---|
| Model, effort, time | Claude Opus 5.6, high, 3 hours | the same |
| Files | the board with nothing placed, its circuit, outline, footprints, rules, brief | the same |
| Tools | KiCad 10.0.6, `pcbnew`, Python with numpy and shapely, Freerouting 2.5.0 | the same |
| pkidl | no | the library, `pkidl-guide.md`, and four lines of prompt |

Both have Freerouting, since pkidl routes with it: without it for both, a difference
could be the router's. Neither has the internet, where the references are: the one host a
container reaches is the model's API. Neither has anyone's own instructions, skills or
memory.

## The boards

| Task | Board | Parts | Why |
|---|---|---|---|
| `usb-parallel` | `pcb-usb-ft245r-parallel-adapter` | 23 | signals, a USB pair, 500 mA |
| `motor-driver` | `bldc-gimbal-1d` | 30 | 1.5 A in, three phases, a part cooled by its pad |

No pkidl board file had been written for either. The currents are this benchmark's own,
and the brief gives them to both agents. A board pkidl cannot express yet, one of four
layers, is a failure of pkidl's and not a board to leave out. The pilot has none.

## The score

**1. Gates.** A board that fails one scores nothing: the circuit, the outline, the holes
and the footprints as given; every part on the board; nothing unconnected; no DRC error
under the task's own rules, whatever the agent did to its copy of them. A footprint can
have an error by itself, a hole with no ring say. So many errors of each kind as the
board with nothing placed has are let be.

**2. Measures**, which fail nothing: the neck of each current the brief states and the
width it needs, track length, vias, split pours, warnings, tokens. The neck is measured
by pkidl's own code, on every board alike.

**3. Judgement.** I am shown the two boards of a task as A and B and pick the one I would
send to fabrication, before the key is opened. A model judges the same views against the
reference (`judge.md`) by PCB Gym's weights. Where it and I disagree, it is the judge that
is in question.

The references are for judging against, and do not pass the gates: they were drawn to
other rules (`usb-parallel`'s has clearances of 0.175 mm).

## Running it

```sh
just bench
```

It needs `podman`, Claude Code and a Claude subscription. The first time, a browser asks to
approve the login (`claude setup-token`), and the token is kept as podman's secret
`board-bench-token`. The token is read from what that command shows, by Linux's `script`.
Anywhere else, or where that breaks, set `CLAUDE_CODE_OAUTH_TOKEN` to it. An API key is
not used, and none goes in to a container. It has been written for Linux on x86-64.

The one command builds the containers, tries each thing in them an attempt needs (and that
the internet is out of reach), runs the attempts one at a time with nobody to answer them,
scores each board and renders each pair. What is done is not done again: stopped, or out of
usage, it carries on when it is run again, and the attempt that was cut short is kept and
not counted. `RUNS=3 just bench` is three attempts at each. Everything is in
`build/attempts/`, which is not tracked: what each agent wrote, its transcript, its score,
the pairs with the key beside each, and `log.txt`.

## The pilot, 2026-12-22

One attempt at each board by each agent. All four boards passed every gate.

| Task | Arm | Minutes | Output tokens |
|---|---|---|---|
| `usb-parallel` | `free` | 7.2 | 46 500 |
| `usb-parallel` | `pkidl` | 8.3 | 50 890 |
| `motor-driver` | `free` | 9.8 | 49 395 |
| `motor-driver` | `pkidl` | 8.4 | 55 461 |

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
a source file is best at. What comes next is a board that has to be changed.
