# Survey: what is laid out again, and who would gain otherwise

Surveyed 2026-12-26 for `docs/design/is-it-possible.md`. A linked source is one I opened.
**[measured]**: my own count, method below. **[inference]**: my reasoning.
**[unverified]**: I saw a summary, not the source.

## In short

- **Most changes to a board are small.** Of 188 real revisions in public KiCad projects, 57% kept
  nine parts in ten and four fifths of the copper where they were.
- **One in five was laid out again, and each time the circuit had changed too.**
- **The same circuit in another shape is rare in what I could count**: 1 of 188 revisions, and that one went
  from 217.7 to 216.8 mm with one part of 38 moved. It is 15 if a fifth of the circuit may differ, and eight of those moved more than a
  quarter of their parts.
- **When people follow a reference layout they keep the arrangement, not the coordinates.** No
  block tool I read about stores that.
- **The reuse that works is bought as a part.** A quarter of the boards carry a ready-made processor or
  radio module.

## What surveys say

| Claim | Who asked, how many | Weight |
|---|---|---|
| 56% of current embedded projects upgrade an earlier product; 44% are new. Nearly the same in five surveys, 2012 to 2017 | [AspenCore 2017](https://staff.emu.edu.tr:443/mehmetbodur/Documents/courses/CMPE423/Notes/2017-embedded-market-study.pdf), 1,223 answers in 2017 | Good, but about products, not boards |
| An upgrade included new software features (50%), a new processor (38%), new connections (24%), forced changes and discontinued parts (17%), other peripherals (14%), other analog parts (11%) | Same, 596 answers, several allowed | **Shape was not among the listed answers** |
| 76% reuse some hardware or hardware IP; 24% reuse none | Same, 865 answers | "Hardware" is not defined. It may be a schematic, or a chip |
| 55% of hardware engineers redesigned boards because of shortages | [Avnet, 2021](https://www.cnx-software.com/2022/03/20/avnet-survey-shows-chip-shortage-impacts-most-designs-increases-engineers-workload/), 530 answers | A distributor asking, in the worst year |
| Redesigning the board when a part is missing: 15%. A pin-compatible part: 17%. A drop-in: 16% | [Avnet, 2023](https://www.eejournal.com/industry_news/avnet-insights-survey-shows-engineers-have-reached-a-turning-point/), 316 answers | The 55% did not last |
| 6.2 respins or prototypes a project | [Lifecycle Insights, 2021](https://siemens.supplyframe.com/pcbdesignexcellence/pdf/2021shiftleft.pdf), over 1,650 answers in six studies | Boards and systems mixed, and respins counted together with prototypes, so it cannot be set beside the 2.9 in `board-design-problems.md`. Siemens [quotes 2.9](https://blogs.sw.siemens.com/electronic-systems-design/2026/06/25/design-today-reuse-tomorrow-mastering-ip-management-for-electronics-teams/) from the same firm |

I found no survey of how much *layout* is reused, or how many boards a company lays out per
product.

**Families without new layouts.** One bare board may be fitted with different parts. In Altium's
assembly variants, "all variants share the same fabricated bare board"
([manual](https://www.altium.com/documentation/altium-designer/design-variants)).

## What the tools reuse

| Tool | What is carried over | What stops it |
|---|---|---|
| [Altium reuse blocks](https://www.altium.com/documentation/altium-designer/schematic/design-reuse/reuse-blocks) | Schematic and drawn layout. One block may hold several layouts | Layouts are drawn one by one |
| [KiCad 10 design blocks](https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html) | A schematic and a drawn fragment | The group must hold "exactly the contents of the design block, with no missing or extra items" |
| KiCad multichannel (same manual) | One drawn channel, copied to others on the same board | Connections must match. Copper on a layer that is not enabled in both is left out silently |
| [Mentor, 2008](https://iconnect007.com//article/16294/design-reuse-fact-or-fiction/16297/design) | A drawn block | "If the available design data is not a perfect match for the reuse content, then the reuse will not be applied" |
| Cadence Allegro modules | A drawn block | "Physical layers do not match". A user with boards of 10 to 18 layers found no good answer **[unverified]**: the forum refused me |

All of them copy geometry. None makes a block again for another stackup, outline or part.
JITX does (`pcb-as-code-architectures.md`).

**Use in public.** KiCad 9 and later record whether a placement area is switched on. Of 381 finished boards,
58 were saved by such a version. None had one on, and none held a linked design
block **[measured]**. The features are new. Eleven boards repeat a schematic sheet of four or
more parts, and in eight of them most copies share one arrangement **[measured]**.

## Why there is less reuse than hoped

1. **It has to match exactly**, as the table shows.
2. **It is adapted each time.** Lin and others write that subcircuits often need other
   values, parts or structure, so that "conceptual reusability of the abstract circuit often does
   not translate into actual reuse" of files ([2023](https://www.eecs.berkeley.edu/~prabal/pubs/papers/lin23unleashing.pdf)). That is about schematics.
3. **People do not trust it.** In [interviews with 15 designers](https://www.eecs.berkeley.edu/~prabal/pubs/papers/lin19beyond.pdf)
   "quality and trust were also barriers to direct re-use". A designer of 30 years, now at Siemens,
   [says the same](https://www.pcdandf.com/pcdesign/index.php/current-issue/289-best-practices/17661-pcb-design-reuse).
4. **The reasons are lost.** Siemens: firms "preserve the design data but fail to preserve the
   engineering reasoning behind it" ([2026](https://blogs.sw.siemens.com/electronic-systems-design/2026/06/18/facilitating-design-reuse-and-ip-management-in-pcb-design/)). It sells a cure for it.

Commenters under [a 2024 article on boards from code](https://hackaday.com/2024/02/06/atopile-wants-you-to-code-schematics)
put it against us. One says a piece of a board is hard to move "not because of the
tools" but because of each circuit's constraints. Another had only ever thought of reusing a
switching regulator, and even that often needs another circuit.

A source might mend points 2 and 4. It does not mend 3: a block made again has never been built in
that form, so it has to earn its trust again **[inference]**.

## Reference layouts: how closely are they followed?

TI says a converter's layout can make "the difference between a robust design and one that
cannot" be produced ([LMR33630](https://ti.com/document-viewer/LMR33630/datasheet/GUID-EEA0597C-5A09-4B22-9506-6BFB11DCCE13)).
I found no measure of whether people follow them, so I made one for one chip.

Raspberry Pi publishes a minimal RP2040 board as [KiCad files](https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip).
It has 14 capacitors and resistors within 9 mm of the chip, on the chip's side. I searched GitHub for boards with
this chip, took the best routed board of each of 73 projects, and asked how many of the 14 have a part of
the same kind in the same place, seen from the chip **[measured]**:

| Same place means within | Median project | By chance (chip turned the wrong way) |
|---|---|---|
| 0.5 mm | 14% | 4% |
| 1.0 mm | 43% | 15% |
| 1.5 mm | 71% | 32% |

Each board is scored by the best of eight ways to lay the reference over it, and each project by its best board, which
flatters the likeness. The column for chance is the mean of the other seven ways, over all 85 boards.

Five of the 73 had 80% or more within 0.5 mm. By their file names, those are copies of the reference board itself. For the rest, the
arrangement is roughly kept, and the coordinates are not.

**Against this:** a capacitor "close to its pin" has few places to go, so some of the likeness is
forced by the chip. One digital chip says little about regulators or radio, where people may copy
more closely. I did not compare tracks.

## Reuse bought ready-made

- **[measured]** About 100 of 381 finished boards, in about 50 of 169 projects, carry a processor or
  radio module, by footprint name: ESP32, Pro Micro, Pico, RFM95 and the like. The search by name gives 113 and 59, with LEDs and
  sockets caught by mistake, and 101 and 51 without them. Power modules are not counted.
- **People pay for it.** In one [2016 comparison](https://www.electronicdesign.com/technologies/industrial/modules/article/21802033/a-power-module-or-discrete-design-for-your-dc-dc-conversion-how-to-choose),
  parts for a 3 A supply cost $10.19 with a module and $4.14 without. TI paid for the article.
- **Why it works [inference].** A module fixes its own stackup, shape and copper, was tested as
  built, and meets the board only at its pads.

## What changes between revisions

**Method.** From the 1,000 most-starred GitHub repositories with the topic `kicad` I drew 320
at random from those under 100 MB, and got 313. Of these, 190 hold KiCad boards and 169 a finished one:
five parts or more, and copper on 90% of nets. A *revision* is a finished
state left alone for 30 days, or the last. I compared each with the one before, matching parts
by KiCad's identifiers and then by reference, and allowing the whole board to be shifted or turned. "Moved" is
more than about 0.05 mm against the other parts. That gave 274 pairs. In 86 nothing physical had changed. The other
**188 pairs come from 71 projects** **[measured]**.

| Kind (each pair counted once) | Pairs | Share |
|---|---|---|
| Circuit changed, at least half the parts stayed put | 95 | 51% |
| **Laid out again**: over half the parts moved | 39 | 21% |
| Same circuit, some parts moved or changed footprint | 18 | 10% |
| Same circuit, outline or holes changed | 14 | 7% |
| Copper only | 14 | 7% |
| Values or layers only | 8 | 4% |

Across the kinds:

- **57% are small**: at most a tenth of the parts moved, and 80% of the copper kept.
- **When the circuit changed**, the median was two parts added and none removed.
- **All 39 boards laid out again also changed their circuit**, at the median by 19% of the parts
  and 12% of the nets. Only three changed under 5% of both.
- **The board's size changed in 30 (16%)**, once with an identical circuit. If up to a
  fifth of parts and nets may differ, it is 15. In six of those the area changed by more than 5%.
- Copper layers changed in 3.

**With other choices.** With 7 days in place of 30 there are 353 pairs: 16% laid out again,
59% small. With 90 days, 110 pairs: 23% and 58%. If "moved" means over 1 mm, 35 are laid out again in place of 39.

**Between boards of one project.** 57 projects have two or more finished boards. In 37, boards
share at least half their parts by value and footprint. Each board and its nearest relative give 81 pairs:

| | Pairs | Projects |
|---|---|---|
| Same circuit, same size | 18 | 10 |
| **Same circuit, another size** | 4 | 4 |
| Another circuit, most shared parts kept in place | 24 | 11 |
| Another circuit, most shared parts laid out again | 34 | 22 |

(One pair fits no row.) Sharing by value can be chance: of the 34 pairs, 18, in 14 projects, also share KiCad's
identifiers and so an origin. With looser rules the second row grows to 6 projects. Two
show the case pkidl was built for: [hexboard](https://github.com/brainsmoke/hexboard), 25 × 447 mm
and again at 406 × 28 mm, with 68 of 70 shared parts moved; and
[a synthesizer module](https://github.com/Windfisch/analog-synth), 72 × 45 and 50 × 80 mm, with 86 of 87
moved. Only one of the four in the second row, hexboard, was laid out again. In two no part moved, and one of those
differs by 0.14 mm. In the fourth 9 of 47 parts moved.

**The fourth row is the commonest here: boards that share half their parts, laid out afresh.** Among the 61 pairs with
a common origin it is second by pairs, 18 against 21 kept in place, and first by projects, 14 against 10. It matches parts by value and
footprint and does not find blocks. By their file names four of the 34 are left and right halves of a keyboard, and at least four are
later versions of one product.

**Forks.** I listed 490 forks of 30 projects with boards (at most 100 forks each; one layout
contest left out). 37 had commits of their own on their main branch, and 11 a changed or new board. One kept the
circuit and changed the size: a logger, from 106 to 100 mm.

**What is wrong with these counts:**

- **They count what was done, not what was wanted.** A low count of new shapes may
  show what they cost, not that nobody wants them. My data cannot tell.
- They are starred, open, mostly hobby projects. The median board has 40 parts. I have no
  data on companies.
- Work before the first finished state is not seen, nor versions kept outside git.
- I tested the comparing program on one board with known changes, and did not check all 274
  results by hand. The scripts are not in this repository.

## Which changes would a source have helped?

The last column is **[inference]**.

| Change | How often | Would making it again from a source help? |
|---|---|---|
| Two parts added, a net changed | Most common | **Only if everything else stays put**, as it does on the drawn board. pkidl lost this, and so did a tool for changes in words (`bench/README.md`) |
| Copper fixed, a part nudged | Common | No |
| Discontinued part, other footprint | 17% of upgrades name forced changes | Some. The reasons for the old surroundings matter |
| Laid out again with a changed circuit | One in five | **Perhaps the best case among revisions.** But the source must take an edited circuit, not only a new outline |
| Shared circuit in another board | Most common between boards | **Yes, if a block can be made again.** This is what copying tools fail at |
| Same circuit, another shape | Rare | Yes, plainly |
| Other layers | 3 of 188 | Yes, but rare |

## Who would gain

In order **[inference]**:

1. **Someone who makes many related boards**, with the same supply and processor in different
   wholes. The gain comes with the second use.
2. **Chip makers and their customers.** A reference layout is followed in spirit and redrawn by each
   customer. One that says which distances matter, and why, would be written once and used often.
3. **Someone taking over a board**, who needs the reasons even if nothing is compiled.
4. **Someone who sells one circuit in many shapes.** I do not know how many there are.

Those with one board and small revisions gain nothing from compiling.

## What matters most for the question

*Should there be a readable source for a circuit board, and what should it say?*

1. **Making the whole board again is seldom what is needed.** A source that cannot leave the rest
   alone is, for the usual revision, worse than none.
2. **"One source, many shapes" is a real case, but too rare in public boards to carry the language
   alone.** A company's list of its boards, with circuits and
   outlines, could change my mind.
3. **The better unit may be the block, not the board [inference].** Boards that share half their parts were laid out afresh in
   22 of the 37 projects with related boards, or 14 by the strict count. How often the shared parts form one block was not measured.
4. **A block should say its arrangement, its critical distances and the reasons, not coordinates.**
   People carry that over from a reference layout, and copying tools leave it out.
5. **It has to bring its proof with it.** Lack of trust stops reuse, so a block made again must
   show its checks at each use.
6. **The reasons are worth writing down even if nothing is ever compiled from them.** A finished
   KiCad board with a short, checked statement of what must stay true would serve the commonest
   change. **This is the strongest rival to pkidl's design, and it should be tried against it.**

So the evidence supports a readable source for *requirements, reasons and blocks*, and not
one whose main promise is to remake whole boards. The test that would settle most of it: one block,
used unchanged on boards it was not made for, against copying the drawn block and mending it.

## What I could not get

- Any count of boards or layout reuse inside a company.
- How often leaving a reference layout causes a failure.
- The Lifecycle Insights study behind the 2.9 respins.
- Boards made in Altium, Cadence or Siemens tools, or on GitLab. All my counts are KiCad on GitHub.
