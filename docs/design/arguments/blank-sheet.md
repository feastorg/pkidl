# From a blank sheet: three answers

Marks: [given] is a finding of the surveys in `docs/survey/` that I did not reopen. [inference] is my own step. Everything else I opened on 2026-12-26: the papers as text, the web pages as extracts.

## What costs most

Finding and reconciling facts costs more than drawing [given: Aberdeen 2014, 187 people, self-reported, vendor-hosted]. Faults that reach the bench are mostly small facts about parts, or sit between parts [given: a few boards].

**Datasheet checking is being solved.** [PCBUnit](https://arxiv.org/pdf/2612.27211) (16 December 2026, Johns Hopkins and Abaka AI) makes an agent judge every part for four kinds of physics. Each limit must be quoted from a cited page, and a separate program does the grading. On 15 open boards it checked all 1,440 parts. A bare agent checked about a third. On the authors' own radar board it explained a fault they had bypassed. The authors measured this themselves.

**Datasheets do not say what the board is for.** On the HackRF One, PCBUnit reported 45 violations and the authors call 42 real. Seven exceed an absolute maximum. Most of the other 35 arise because the radio tunes wider than its parts are specified for. That looks like a choice, not a mistake, in a product [made since 2014](https://hackrf.readthedocs.io/en/latest/list_of_hardware_revisions.html) [inference]. A checker without the purpose cannot tell the two apart.

I sorted the 12 errata of one board, [ATRI revision A](https://www.phys.hawaii.edu/~idlab/taskAndSchedule/ARA/ATRI_revB_overview.pdf) (I read a saved text copy).

| What would have caught it | Count | Which |
|---|---|---|
| Part documents and the netlist | 5 | two footprints, missing regulator capacitors, two sets of missing pull resistors |
| One line about purpose or surroundings | 5 | collision with the computer board, swapped PCIe pair, wrong supply chosen, ungrounded shields, timer capacitor against its load |
| Cannot tell | 2 | a label, a pass-transistor circuit |

This is one board, one reader and hindsight. The designer might never have written the line.

## Answer 1: a page of purpose beside the ordinary board

**What it is.** A page or two, kept with the normal KiCad files, says what the board must do, what it connects to, and which rule breaks are accepted and why. Agents derive every other check from datasheets and netlist, and a separate program grades them.

**Solves.** Faults between parts, lost reasons, repeated argument over the same warnings, and safe substitution.

**Does not solve.** Drawing effort, shortages, or trust in someone else's layout.

**Why it has not been done.** The pieces exist apart.
- [Siemens sells schematic analysis](https://blogs.sw.siemens.com/electronic-systems-design/2017/11/04/a-brief-introduction-to-schematic-integrity-analysis/). I found no independent count of what it catches.
- [DRCY](https://arxiv.org/pdf/2603.15672) reviews schematics against datasheets in production use. Its paper gives no detection or false-alarm rate that I could find.
- PCBUnit's prompt says "find the electrical problems on this board". It supplies no statement of purpose.
- Requirement documents go stale because nothing reads them [inference].

**First version, about three weeks for one person** [inference]. One file format, one script that ties each line to nets and parts, and an existing checker behind it. I did not establish whether PCBUnit's code can be had.

**Cheapest test.** See "What I would build".

**Readable source?** Yes, but it is not the board. It holds only what cannot be derived:

```
supply: USB 5 V, or one lithium cell 3.0 to 4.2 V, or both at once
state battery-only: USB data pins may be live; the cell must still feed the load
J3 mates with: Pi header, seen from above, pin 1 at top left
U4 substitutes: any 3.3 V part with the same pinout and at least 500 mA
accepted: RF switch used above 3 GHz; loss measured, fine for this use
not checked: emissions
```

It should hold no connections, coordinates or copied datasheet limits. A second copy creates the disagreement we want to remove [inference].

## Answer 2: stop designing the common parts

**What it is.** Power, processor, radio, USB and charging are bought as small, tested, solder-down modules with published measurements. The custom board is only a carrier with connectors and wide-spaced wiring.

**Solves.** Layout skill, trust in reuse, most datasheet reading, and re-qualification when a chip disappears, provided the module maker keeps the pinout.

**Does not solve.** Small size, high volume, unusual analogue or radio work, or faults between modules.

**Why it has not been done, or failed.** For processors and radios it has succeeded: 48 of 169 public projects carry such a module [given]. For the rest, price and size count against it. In a comparison paid for by TI, a 3 A supply cost $10.19 as a module and $4.14 in parts [given]. Gumstix sold drag-and-drop carrier boards in 2013 at [$1,999 set-up and $52.38 each](https://www.cnx-software.com/2013/02/15/gumstix-introduces-geppetto-web-platform-to-design-custom-embedded-boards/). I found no account of how well it sold. Microsoft's Gadgeteer modules stopped too, with [no official reason in the forum thread](https://forums.ghielectronics.com/t/goodbye-gadgeteer/20120).

**First version, six to eight weeks including two board orders** [inference]. Five modules, one shared footprint family, one measured data page each, and three carriers built from them.

**Cheapest test, two days at a desk.** Take 30 finished public boards. Replace every circuit that a module on sale today could replace. Record cost and area. If fewer than a third keep their outline and stay within $15 a board, it is a niche.

**Readable source?** No. A parts list and a wiring table say it all.

## Answer 3: make the first board a measuring instrument

**What it is.** Accept that the first board will be wrong, and order it early with probe pads, breakable links and spare footprints. A cheap bench rig then powers it in safe order, measures every rail and signal, and names the fault, so one respin fixes everything.

**Solves.** Faults no document mentions, slow debugging, and the second and third respin. In a University of Washington study, [8 engineers](https://ubicomplab.cs.washington.edu/pdfs/augmented_silkscreen.pdf) described constant switching between schematic, layout and instruments.

**Does not solve.** The first respin, wrong purpose, shortages, or dense boards with no room for pads.

**Why it has not been done.** [Pinpoint](https://shape.stanford.edu/research/pinpoint/pinpoint.pdf) (Stanford, 2019) did much of it. The microcontroller and oscilloscope cost $140, plus about $25 of parts at 100-off prices. Six students and researchers each found a planted short. It needed 3.9 mm² per pad, handled 16 sites, and worked well only to about 1 MHz. Its authors name altered routing as the basic obstacle. Users also wanted to be told what to test, which agents may now do [inference]. [JARVIS](https://arxiv.org/pdf/2611.26503) built and tested a board with no human action in 2 h 39 min, but that was one simple filter.

**First version, five weeks** [inference]. A bench supply, a cheap oscilloscope, a multiplexer and a pogo-pin jig, with a person placing the board.

**Cheapest test, one day at a desk.** In public revision logs, count the faults fixed in a second or later respin that were already on the first board. If under a quarter were, finding everything at once saves little.

**Readable source?** No. It needs expected readings, which can be generated. A person reads the result: "3.3 V rail reads 2.9 V under load; Q1 is not fully on."

## What I would build

Answer 1, but only the page and its link to the checks. I would not write another datasheet checker, since at least three groups have one. Answer 2 needs a manufacturer. Answer 3 is the best second step, because the same page supplies its expected readings.

**The test, about two weeks.** Take ten boards whose later corrections are known, preferably private, because public errata may already have been seen by the models. Freeze the first revision. Compare:

1. files and datasheets only;
2. the same plus a page written by someone who has not seen the errata;
3. the same plus a general checklist, which guards against "any extra text helps".

Count known faults caught, unwanted findings, and minutes spent writing. I would drop the page if it catches less than a fifth more of the known faults than arm 1, or does no better than arm 3, or takes over two hours a board. The thresholds are mine.

## Evidence against my choice

- The page may be written wrongly by the same person who made the mistake. In the dead level-shifter board, [the author's own numbering was wrong](https://tinycomputers.io/posts/how-a-pin-numbering-bug-killed-a-pcb.html).
- In the [ESP32-C6 case](https://westlakesys.com/articles/ai-designed-pcb-review-case-study/) the major fault was found from files alone, by tracing three datasheets together. The reviewer sells reviews.
- A schematic with good notes may do as well.
- Better models may infer purpose from the circuit.
- Even checked findings are noisy. One vendor's example had [16 rule hits and 4 genuine defects](https://www.electronicdesign.com/technologies/eda/article/55417978/e-sharp-ab-ai-design-review-why-generative-models-alone-cant-check-a-schematic) on one board.

## What I could not get

The surveys behind the usual respin figures, any independent count of respin causes, hours of bring-up, false-alarm rates for commercial reviewers, or sales figures for Geppetto. Four trade articles refused my request: on BootLoop's bench tool, Circuit Mind's reviewer, false alarms in review, and modules against chips.

## What the checks found

Two checks tried to refute the claims above, on 2026-12-26. The argument stands as it was written. These claims do not, or not whole:

- **PCBUnit's prompt gives no statement of purpose: wrong, and Answer 1 rests on it.** The next sentences of [the same prompt](https://arxiv.org/pdf/2612.27211) (appendix A.1) say to
  assess the board "under reasonable operating conditions", by "the operating ranges in the product documentation and the standards the product claims to
  comply with". HackRF One was named to it, and it cites that product's documents. It found the 35 *because* it knew the 1 MHz to 6 GHz range.
  - *What falls:* the example for "a checker without the purpose cannot tell the two apart". This checker had the purpose. "The pieces exist apart" is weaker too, for part of the
    page is already read where a product has documents.
  - *What stands:* nobody had told it that the overreach was accepted. That supports the lines `accepted:` and `not checked:`, and not a whole page of purpose. The rest of the
    page now leans on ATRI's errata, below, and on boards that have no product documents, which I did not test.
  - *For the test:* the first arm has to be given whatever product documents exist, or the page will win by what a checker would be told anyway.
- **Five of ATRI's 12 errata needed a line about purpose: beyond telling.** Two are clear, the collision and the supply that was chosen. The timer capacitor,
  the PCIe pair and the shields may follow from data sheets, the bus standard or the netlist. So it is between 2 and 5, on one board.
- **"Datasheet checking is being solved": in part.** The figures are right, but the program refuses to go on until every part has a verdict and every quote is found, so full
  coverage is forced. The paper gives no rate of missed faults. Two of its three false reports on HackRF One were a wrong limit, quoted correctly.
- **"A product made since 2014": in part.** The radio switches behind the seven worst violations came with r6 in 2020, and again with r8. Boards r1 to r4 and r7 had another.
  The paper does not say which revision it checked. That a product ships does not show that its rule breaks were chosen.
- **48 of 169 projects with a module: about 50.** The exact count cannot be traced (`docs/survey/reuse-and-variants.md`). The size is right.
