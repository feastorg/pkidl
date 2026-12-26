# The case against a compiled source for boards

Written 2026-12-26 for `docs/design/is-it-possible.md`. I argue one side. I opened every linked source.
**[measured]** is a count made in this repository. **[inference]** is my own step.

## Position

**It is not impossible. It is not worth having.** I found nothing that shows boards cannot be compiled.

A better placer and router would be worth much. So would a checked list of what a board needs. A *language for layout*
between the two adds little to either, even with perfect tools.

I leave out what is merely unfinished: the hangs, the 79 minutes, most of the failed compiles.

## The argument

### 1. A perfect compiler makes most of the source unnecessary

I counted the calls in the 13 sources of `experiments/floorplan/sources/` **[measured]**. A call in a loop counts once.

| What the call says | Calls |
|---|---|
| Arrangement: `place`, `row`, `decouple`, `align`, `stitch`, `apart` | 253 (62 %) |
| Facts and rules: currents, pours, labels, keep-outs, rails, pin names | 154 (38 %) |

A perfect placer needs no advice on arrangement. It needs the circuit, the facts, and what must be true at the end. Some of the 253
are such needs, a capacitor by its pin say, and belong on a list. The rest is help for a weak tool.

With a weak placer the advice is needed, but it is advice for one outline: 17 of 43 other targets passed.

So the layout half of the language is either redundant or tied to its board **[inference]**. This is my main point.

### 2. The other half is a list, and it exists without the language

To make the next trial fair, what each board must be was written down apart from its source. `bench/retarget.toml` does it for six boards in 50
points. A program checks 49 of them on any KiCad board, whoever drew it **[measured]**.

The sources did not hold all such facts. Of the 17 boards that passed, eight were turned down, mostly for something the source had in a comment or
nowhere: which way a header lies, room for screw heads. A perfect compiler could make the same mistakes.

### 3. The gain from good automation is not the language's

If layout became free, a KiCad schematic and that list would get the board too. In `experiments/limits/`, five general rules and
no board-specific word connected 9 of 17 boards **[measured]**. The credit is the solver's.

### 4. Boards lack what made a language pay for chips

A few lines of a chip language can become thousands of gates. In a board, each part is still chosen and named **[inference]**. The places
of all 641 corpus parts pack into 762 bytes; the sources take 479 to 1,823 bytes each **[measured]**. They hold more than places, so
this is not like for like.

The nearest cousin is analog chip layout, where place is part of the function. [A 2022 survey][lin22] says that after decades designers "still
prefer manual design methodologies in practice".

### 5. A new compile is a new, untested object

Software tests run again for nothing. A board made again has new copper, and the bench proved the old. Heat, noise and emissions have
to be shown again, on hardware **[inference]**. A compiler that keeps the old copper does what an editor does.

Clean checks do not close the gap. In [PrimePCB][prime], 56 of 127 audited boards that passed the design rules and were connected still failed
electrical, fit or craft rules. Agents made those boards.

### 6. The case that suits it best is rare, as far as I can count

Of 188 revisions in 71 public KiCad projects, 57 % moved at most a tenth of the parts and kept four fifths of the copper. The same circuit
in another size came up once, or 15 times if a fifth of the circuit may differ (`docs/survey/reuse-and-variants.md`) **[measured]**. On small
changes a perfect compiler can at best equal the editor.

### 7. Some costly mistakes are made before layout

- A [level shifter generated from Python][tiny], its "single source of truth", came back dead. Two parts of the code numbered the headers
  differently. All checks passed.
- [An ESP32 board built with Python generators][west] passed every rule check and weeks of bench work. A blind review, by a seller of reviews, still made 21
  findings. Its final copper was routed by hand and copied back into the code.

A perfect router would have saved neither.

### 8. Many designers do not ask for it

In a [Berkeley study][lin] of a mock-up, five of ten named the learning curve against its code form, and four found code harder to work with than a
schematic. Some did value code for repetition.

## The best answers of the other side

**"Relations beat coordinates, 91 % to 23 %."** This is their best evidence: [RAC][rac], nine models, 98 tasks. It also beat handing over requirements
alone, at 74 %, and unchanged relations fitted 411 of 459 resized boards.

Relations are a good way to instruct a solver. But one task asks for J1 at the top edge, capacitors near U1's pins and two filter
groups kept together, and the relations submitted say the same again. So it shows that needs must *reach* the solver, not that a person should
keep and read a program of them **[inference]**. The resized boards were synthetic, and only layouts that had passed were resized: from the start it is 58.5 %.

**"Blocks."** Here I am least sure. Shared circuitry laid out again in a different whole was the commonest repeat, 34 of 81 pairs, and no
copying tool in the survey handles it well. A perfect placer would, given a sub-circuit and its needs. That is a schematic sheet with a list **[inference]**.

**"Low demand may be the price of doing it."** It may. My counts cannot tell.

**"Layout has been compiled."** Yes: [Dion's router][dion] did all 13 Titan boards with no failure, in the 1980s. But the coprocessor board's
placement was made "manually using an interactive graphics editor over a period of months". That is a case for a router.

**"Maps were compiled."** [The Dutch agency][kad] did it, from a detailed master map and general rules. That favours general rules over a source for each thing **[inference]**.

**"Your list is a language."** It needs a small, exact vocabulary: `bench/wanted.py` takes 845 lines to check it. I grant the word. But nothing has to be
compiled from it.

## The claim that would sink this

> The same facts, as a checked list beside a KiCad schematic, give as good a board for no more work, on a new shape and for a block used again.

If that is false, a source is worth having and I am wrong. It is also my weakest claim, for nobody has tried it. Some arrangement may be neither a need
nor something to leave to a tool. Or the list may grow harder to keep than a source.

## The cheapest tests

| Test | What it would show | Cost |
|---|---|---|
| **1. The six planned pairs, with a third arm**: the same list and solver, general rules, no board source | As planned, a win for `source` could be the solver's. If `source` beats both, my case is lost. If the third arm equals it, the language adds nothing. If `free` wins, that says little about perfect tools | At most 18 attempts of 3 hours, and a way to feed the list to the solver |
| **2. One block on three boards it was not made for**, against its sub-circuit with a list, and against copying the drawn block | Whether blocks need a layout language. I could well lose here | One block written three ways, nine layouts |
| **3. Known faults, on paper**: would a source, a list or neither have stopped each? | If a source stops clearly more, points 2 and 7 fall | Published errata, two readers, no layouts |
| **4. Ask firms with product families** how often they lay out one circuit in another shape, or wanted to | Whether point 6 is a fact or a gap in my data | A few conversations |

Test 1 decides most.

## Against my own evidence

- I alone sorted the calls, and the sources were written for a weak placer.
- The lists were written for boards that existed. New boards may be harder.
- The revision counts are of public, mostly hobby projects.

## What I could not get

- Any trial of a list against a source, or of people reviewing a board from each.
- Any count from companies of variants, or an account of giving up a board language.

## What the checks found

Two checks tried to refute the claims above, on 2026-12-26. The argument stands as it was written. These claims do not, or not whole:

- **The 62 % (point 1, my main point).** The count is right, but it is not the half that a perfect placer could do without. By pkidl's own rule for
  what may never be given up, 164 of the 253 calls hold at least one must, so at most 89 are only advice. That rule is
  generous, and a good default might supply some of the 164. The 154 leave out `must`, `route` and the calls that name pins.
- **"Advice for one outline: 17 of 43" (point 1).** Wrong trial. None of those 26 failures was put down to a number for one outline, and
  four of the 43 were not new outlines (on new outlines it is 16 of 39). The evidence is in the first trial: 15 of its 36 failures were such numbers.
- **The 50 points (point 2).** Right, but each has its own entry in a program, by board, part and pin. "Any KiCad board" means any layout of these same
  circuits. Currents and rules are given apart from the list, and no board has been made from it.
- **"The credit is the solver's" (point 3).** This does not follow. One of the nine left no finished board, and of the other eight one was
  fit to make. With the same solver and a longer search the ten older sources all pass on their own outlines. The five rules connected seven of those ten
  circuits, none fit to make. The sources were tuned for those boards, so it is no fair trial, but what it shows favours stating the facts of a board.
- **762 bytes against 479 to 1,823 (point 4).** 762 is to 1 mm and a quarter turn, by a rule that knows the circuit and outline, and without the
  face a part is on. The sources take 451 to 1,774 bytes by zlib (`experiments/limits/measure.py sources`). The older figures cannot be traced.
- **Analog designers "still prefer manual" (point 4).** One sentence in the introduction of a review of methods, with no source. No designer was asked.
- **56 of 127 (point 5).** Right, from three GPT set-ups, by the benchmark's own rules. Twelve more were left undecided. All 50 original public
  boards scored zero with the same verifier, on tasks altered from them. So a failure is not proof of a board that would not work.
- **RAC (the other side's best answers).** The 459 are changed layouts: 306 with a resized board, of which 259 passed, and 153 with smaller footprints, of
  which 152 did. In the task I describe, the relations also name a pin for each capacitor and choose between "tight" and "close", so they
  say a little more than the requirement.
- **34 of 81 pairs (blocks).** Right, but it counts boards that share half their parts, not blocks. Among pairs with a common origin it is second, 18
  against 21 kept in place.
- **The 79 minutes** I leave out were of a tool for changes in words, and not of a board file. On that revision the pkidl board file took about 4
  minutes, against 8 with KiCad files alone, and disturbed more.

[lin22]: https://zhywhite.github.io/paper/ANALOG_ICSICT2022_Lin.pdf
[prime]: https://arxiv.org/pdf/2612.31262
[tiny]: https://tinycomputers.io/posts/how-a-pin-numbering-bug-killed-a-pcb.html
[west]: https://westlakesys.com/articles/ai-designed-pcb-review-case-study/
[lin]: https://people.eecs.berkeley.edu/~bjoern/papers/lin-beyond-chi2019.pdf
[rac]: https://arxiv.org/pdf/2610.20935
[dion]: https://ftp.mirrorservice.org/sites/www.bitsavers.org/pdf/dec/tech_reports/WRL-88-1.pdf
[kad]: https://repository.tudelft.nl/file/File_ceacf7db-7148-49f5-9c95-c813cb9adcbd
