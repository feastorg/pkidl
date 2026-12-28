# The source: what a board is written in

Written 2026-12-22, beside [`compiler.md`](compiler.md). **Status: agreed on 2026-12-22 as the direction;
the words are still first tries.** None of it runs. `docs/design/board-files.md` has the language as it is built today.

## What it is for

One language, for people and for AI alike. It says what the board is and why, in as few words as
that takes. It has no coordinate in it, but for what is fixed from outside. A person who has never
seen the board can read the file and know what matters on it.

## What it looks like

The power stage of `solar-charger`:

```python
@block
def buck(vin, vout, sense, gnd, hi, lo, *, i_in=5 * A, i_out=6 * A):
    sw = Net()
    q_hi = NFET(d=vin, g=hi, s=sw, n=2)
    q_lo = NFET(d=sw, g=lo, s=gnd, n=2)
    coil = COIL(sw, sense, value=3.3 * uH)
    shunt = SHUNT(sense, vout, value=10 * mOhm, n=2)
    c_in = C0805(vin, gnd, value=1 * uF, n=2)

    flow(vin, q_hi, i=i_in)
    flow(q_hi, coil, shunt, vout, i=i_out)
    flow(gnd, q_lo, coil, i=i_out)
    loop(c_in, q_hi, q_lo, why="switches fast: keep it small")
    small(sw, why="radiates")
    much(vin, gnd, why="cools the transistors")

    stack(row(*c_in), row(*q_hi), row(*q_lo))
    right_of(q_hi, coil)
    near(shunt, coil.b, within=10 * mm)
    whole(gnd, on=RETURN, under=[*q_hi, *q_lo], why="the loop returns here")
```

Three kinds of statement, in one block: the **circuit**, what it **needs**, and how it is
**arranged**. Of the tools surveyed none has all three together
(`docs/survey/pcb-as-code-architectures.md`).

As a trial, this block and the whole of `usb-parallel` were written this way. The circuits they
give are those in the corpus. `usb-parallel` took 26 lines with its circuit in it, where today's
`board.py` has 48 beside a `circuit.json` of 280. It says less of turns and spacing than today's
does. Whether these arrangements can be laid out has not been tried.

## The rules of it

1. **Python is the way in,** as a library, with no new syntax. The IR is what is standard, so
   another language can be a way in too.
2. **The circuit is in the source.** A circuit drawn in KiCad can come in instead. Its nets and
   parts then have the names they have there, and the source adds needs and arrangement to them.
3. **Parts are a library of their own**, an input like the process. A part has named pins, its
   limits, its footprint, and which other parts may stand in for it.
4. **A name is the way to a thing**: `supply.buck.q_hi`. The reference on the silkscreen, `Q101`,
   is given once and kept. A rename is declared. Parts made in a loop are named by what they
   serve, `series[D3]`, and never by a count. Where the source gives no such key, it is an error
   to ask for the layout to be kept.
5. **Layers are named by what they do**: `RETURN`, `POWER`, `FRONT`. The process says which layer
   that is, so going from two layers to four does not have to change the source.
6. **A `why` goes with a need**, and comes back in every message about it.

## How firm a statement is

A rule that the compiler never goes against the source would punish whoever writes most: a single
`row` fixes the order of 13 of the 23 parts of `usb-parallel`. So there are three strengths.

| | Who decided | May the compiler give it up? |
|---|---|---|
| **must** | The author, by saying so | Never. It stops, and says what clashes |
| **prefer** | The author. Arrangement is this unless told otherwise | Yes, if that is the least harm, and it is reported |
| **chosen** | The compiler | Yes |

Needs, such as a current or a limit on a loop, are *must*. What is read out of an old board is
*chosen*.

## Where decisions are kept

Three files are committed, and the first wins over the second, and that over the third.

| File | Holds | Who writes it |
|---|---|---|
| **The source** | What was said | An author |
| **The decisions** | What was chosen: arrangement, and each route in its readable form, a line each | The compiler. An author may edit it, or move a line into the source |
| **The board** | The KiCad file, which is also the old board next time | The compiler, and hands in KiCad |

Where two disagree the higher one wins, and the difference is reported. Copper that was drawn by
hand is marked *drawn*: it is kept, checked and counted, and is not turned into source. If it goes
against the source, that is an error that names both.

The triangles of level 3 are generated, and are not committed. After a merge they are made again.

**A pull request shows** the change to the source, the change to the decisions, what changed in
sign-off, and a picture of before and after.

## Places kept for later

These need a place in level 1 now, or it is made twice: parts left unfitted and variants; parts
that may stand in; test points and fiducials, which are in no circuit; keep-outs and limits on
height; layers by what they do.

These can wait: panels, drawing on the silkscreen, tracks tuned to a length, rules of assembly
(they belong to the process), and a schematic drawn for people.

## Not settled

- The words. `flow`, `loop`, `much` and the rest are first tries.
- How a block's versions are named and brought up to date.
- Whether people want it. Only trying it on them will tell, and `compiler.md` has a step for that.
