# Survey: what goes wrong in board design, and what it costs

Surveyed 2026-12-26. A linked source was opened, unless it is marked. **[unverified]** is a claim whose
source I did not open. **[inference]** is my own step. Most figures come from firms that sell a cure, so I
name who measured and how many answered.

## In short

- A board is commonly said to take 2.9 respins. That rests on one firm's survey, which I could not open. I found no
  survey that counts the causes.
- The best-supported loss of time is finding and reconciling information, not drawing.
- The faults that reach the bench are mostly small facts about parts: a value, a pull resistor, a pin
  order, a rating. Rule checks cannot see them, because nobody told the tool the fact.
- The reason for a choice is rarely kept. In one maker's log of 81 changes, 20 say why.
- Late parts trouble is common, and is mostly not a design-tool problem.

## Respins and their price

| Figure | Who measured, on what |
|---|---|
| 2.9 respins a project, $28,482 each, so $82,600 | Lifecycle Insights, September 2018, [as quoted here][ic133]. [Another report][ic113] gives the same total and 16 days. I found no sample size |
| 2.9 respins, but $44,000 and 8.5 days each | The same firm, [as quoted by a seller of review tools][cadstrom] |
| 2.8 respins, $46,000 each | The same firm, [as quoted by Altium][altium], with no year or sample |
| Best companies 1 re-spin, worst 3; $13,000 and $36,000 each | Aberdeen, 2007 **[unverified]**, page refused |
| Nearly 60 % of designers have 1 to 5 respins a year; 81 % see no rise | [PCD&F salary survey, 2025][pcdf]; sample not stated |
| Nearly $2 million a week to keep a large project running, so that is what a week's delay costs | [One consultant's story][ritchey] of one budget |

The three prices quoted from this firm run from $28,482 to $46,000. I trust "two or three, tens of thousands of dollars in a
company" and no more. The same firm reported 6.2 respins or prototypes a project in 2021, boards and systems mixed
(`reuse-and-variants.md`), so what is counted matters as much as the count. The price of the board is the small part: the delay costs more **[inference]**.
"90 % of first prototypes fail" is [repeated by a vendor][cadstrom], and counts any missed goal. I would not use it.

### Causes, from boards rather than surveys

I read four public revision histories. They are not a fair sample: these makers publish.

- **[Olimex A10/A20 LIME][lime]**, revisions B to J, 81 numbered changes, sorted by me: 22 circuits or options
  added or removed, 21 resistor or capacitor values, 13 parts swapped, 11 placement, routing or mechanical,
  10 packages or footprints, 4 labels. Many are improvements, not faults.
- **[ATRI][atri]**, a university board, 12 errata on revision A: 7 circuit details (missing pull resistors and
  capacitors, a small timing capacitor), 2 wrong footprints, 1 swapped pair, 1 collision, 1 label.
- **[A Colour Maximite 2 clone][cmm2]**: a missing memory address line, missing mounting holes, a reversed connector.
  A wrong pin-1 mark is listed in revisions A, B, C and D. It was known and still shipped.
- **[HackRF One][hackrf]**: no design change for r1 to r4 (2014 to 2020). Then one radio switch was changed, changed
  back, and changed again in r6, r7 and r8, and r10 undid most of r9. The page says that revisions
  exist mainly to deal with changes in which parts can be had. It gives no reason for each change.

Two engineers' cases fit. One respin came from [a transistor with too little gain][single] after 12 V became 5 V, at a
cost "in the millions". The other came from the order in which two supplies start: no power expert had been in the review.

## Where the hours go

I found no measurement of a whole board, stage by stage. The pieces:

- **Finding things.** Designers report [29 % of their time searching for board information, and 24 % correcting
  data that disagrees][ab967] (Aberdeen, 187 respondents, 2014, report hosted by a tool vendor). The best fifth
  report 13 % on corrections. These are self-reports and may overlap.
- **Against that:** in [the 2025 salary survey][pcdf], 61 % spend over half their week on design itself.
- **Placement and routing** dominate the layout job. [One bureau's sample quote][optimum], 544 parts on 8 layers, gives
  library 0.5 days, placement 3.5, copper 4, outputs 1. It is one quote, and its stated total of 64 hours does not
  match its own 9 days.
- **From finished schematic to release** takes [about three months on average][normal] (Aberdeen for Siemens; the
  number of respondents is not given). Set beside that quote, much of the time is waiting,
  review and change **[inference]**; the boards are different.
- **Schematic entry** is [largely copying reference circuits by hand][lin] (15 interviews, half or more of them
  students or researchers). The creative work is the architecture and the choice of parts, before the tool opens.
- **Fabrication queries.** The engineering director of one flex-board maker says [about 60 % of jobs are held][omni],
  first of all for documentation: a drill chart that disagrees with the drill file, an impedance width that is on no layer.
- **Bring-up.** I found complaints and no hours.

## What is found late, and why

- **Parts.** In the shortage, [55 % of hardware engineers redesigned boards][avnet] (Avnet, 530 customers, late 2021).
  In Avnet's later survey, [15 % named redesign][avnet23] as their answer to a missing part; the question differs.
- **Emissions.** Test houses and instrument makers say [about half of products fail at first][emc]. The original paper is
  **[unverified]**, and the cause may be the case or the cable, not the board.
- **Interaction between parts.** A [blind review of one battery board][west] found a path from a USB data pin through a
  protection chip to the gate of the battery switch. Each part followed its own datasheet. The bench had logged the
  voltage drop and left it unexplained. The reviewer sells reviews.
- **Obsolescence.** [Defence programmes reported 4,562 cases][bis] (35 organisations, 2014). Four in five were
  settled by an approved part, a last purchase or a simple substitute, at $1,000 to $12,600 on average.
  Redesign was 4 % of cases, at $1.1 million for an assembly or $10.3 million for a system. Count times average puts about 83 % of the cost in that 4 %
  **[inference]**. Only 63 % of cases are electronic, and all are military, so this is not a price for ordinary boards.

The common thread: a rule check compares the drawing with rules. These faults compare the drawing with a
datasheet, a load, a market or another part.

## What is lost

- **Why.** In the LIME log I count 20 of 81 changes with any purpose given, read generously. One supply was lowered to
  about 1.38 V in revision F, and raised again in G because one of the processors does not support it.
- **Between boards.** The LIME, [LIME2][lime2] and [MICRO][micro] logs each correct nine capacitors around the same power
  chip. Only the last two say it was to match the maker's recommendation. One fact was wrong three times.
- **Working.** One interviewee said the method behind a hand calculation [was often not kept, and had to be found
  again][lin].
- **People.** [47 % of surveyed designers][pcdf] plan to stay in their role only 1 to 5 more years, and 29 % have more
  than 30 years behind them. What leaves with them is not measured.
- **Agreement between files.** [57 % of ordinary companies][ab967] keep schematic and parts list in step, and 40 % version
  every element.

## What reviewers look for, and miss

I sorted the 60 boxes of [a well-known schematic checklist][chk]. By my reading, 20 can be judged from the drawing if pin
types are known. The other 40 need a fact that is not on it: a rating, a load, an errata sheet, a start-up order.

- The usual electrical check helps little. Of 15 designers, [six used it, all with caveats, and five said they did
  not][lin]: "Very few true positives". Nobody said they skipped the layout check.
- Omissions are harder to see than mistakes, the same designers said.
- A [2003 study of NASA reviews][nasa] found informal technical reviews inconsistent, and cites a finding that 80 % of
  review failures come from poor preparation. It is about spacecraft, not boards.
- Reviewers miss worst cases, unusual power states, and faults between two blocks reviewed apart, by
  [one reviewer's account][west2].

## Who has which problem

| | Hobbyist | Small company | Large company | An agent that designs boards |
|---|---|---|---|---|
| Worst cost | Weeks of waiting, a wrong footprint | A late launch; cash | Delay; redesign of old products | A wrong board that looks right |
| Main lack | Experience | Someone else to review; production knowledge | One agreed version among many people | Facts about parts, and a way to know what is unchecked |
| Evidence | [Forum posts][drill], thin | [25 interviews][btp]: about half of creators had made no profit | The surveys above | One board; benchmarks |

The entries are my summary **[inference]**. For agents, [HWE-Bench][hwe] reports that the best of six
models got 8.15 % of schematic tasks fully right, though 78 % of static checks passed. The agent-designed board above had no rule
violations and four review passes, and [still drew 21 findings][west], one major. It also worked on the bench.

## The problems, ranked

The order is my judgement **[inference]**. No source compares them all.

| | Problem | Cost each | How many have it | Kind | What people do now |
|---|---|---|---|---|---|
| 1 | Circuit wrong against a datasheet, load or neighbour | A respin, sometimes far more | Nearly all | Knowledge, then checking | Reference circuits, checklists, a senior reviewer |
| 2 | Information scattered or in disagreement | Hours every week | Most companies | Knowledge and records | Shared libraries, version control, folders |
| 3 | Part unavailable or obsolete | Small, or a full redesign | Most, in waves | Market; knowledge of what may replace it | Second sources, stock, pads for two parts |
| 4 | Product fails emissions or other approval | Retest, often a respin | Perhaps half of products | Knowledge and physics | Early tests, rules of thumb |
| 5 | Reasons lost | Repeats of 1 and 3 | Nearly all | Knowledge | Notes, memory, asking |
| 6 | Wrong symbol, footprint or pin order | A respin or a bodge | Nearly all, hobbyists most | Knowledge of a part, and checking | Drawing their own, printing at 1:1 |
| 7 | Placement and routing effort | Days a board | All | Drawing | Hand work with an assisted router |
| 8 | Fabrication queries | Days | Many; one shop's figure | Records and handover | Fabricator's checks, templates |
| 9 | Copying reference circuits | Hours | All | Drawing | Copy and paste, modules |

Only 7 and 9 are chiefly about drawing.

## Evidence against these findings

- A readable source may not be wanted. Shown a mock-up of a code interface, [five of ten designers named the learning
  curve as a disadvantage, and four found code harder to work with than a schematic][lin]. Nobody wrote code in the study. One [designer of hundreds of boards][hn1] says schematics already carry function,
  constraints and notes, and that he has no interest in describing circuits in text.
- Written facts can be wrong too. [Another practitioner][hn2] says shared symbols and footprints "always contain mistakes" and draws his
  own. He also says that capturing every relevant property is virtually impossible.
- Much is reused already: [79 % of embedded projects reuse hardware][emb] (655 responses, 2023). Reuse did not stop the
  capacitor fault above.
- Better record-keeping goes with better results in the Aberdeen reports. That is correlation: the best firms do many things well.
- Respins may be cheap and sensible. For a hobbyist, a second board can cost less than the analysis **[inference]**.

## What I could not get

- The Lifecycle Insights and Intertek originals, and Aberdeen's 2007 report.
- Embedded market studies for 2013 to 2019, which split project time by stage: the sites refused or timed out.
- An EE Times survey on search time, BeagleBone's revision history, and any fabricator's records of held jobs.
- Any count of respin causes with a stated sample, or a controlled study of board review.

## What matters most for the question

*Should there be a readable source for a circuit board, and what should it say?*

1. **The evidence supports writing down facts and reasons. It does not show that the record must be code,** or that it must
   replace the drawing. A schematic with checked notes might serve.
2. **It should say what the drawing cannot:** each rail's range and load, each part's limits with the datasheet page,
   the states the board can be in, what must be near or far from what, and why.
3. **It should be checkable.** The dear faults sit between parts, so limits must be compared across a connection, in each
   power state, at the worst case. A comment that nothing checks goes stale **[inference]**.
4. **It should say what was not checked.** In the case above a clean report did not mean a sound board.
5. **Facts about a part should be kept once and shared by boards.** Otherwise the same error is corrected board by board.
6. **It should say what may be substituted,** since parts change more often than intent.
7. **A source that only restates connections or coordinates answers problems 7 and 9 at most.** If exact copper has to be
   in the text, that is a cost to be justified, not a benefit **[inference]**.
8. **What would change my mind:** take known respins, and count how many a source of this kind would have stopped before
   ordering, and how long it took to write. I found nobody who has done this.

[ic133]: https://iconnect007.com/article/133038/beyond-design-pcb-design-strategies-to-reduce-costs/133041/design
[ic113]: https://iconnect007.com/index.php/article/113829/new-mentor-xpedition-platform-delivers-shift-left-multi-dimensional-verification/113832?skin=design
[cadstrom]: https://www.cadstrom.io/resources/the-hidden-cost-of-pcb-respins-why-90-of-first-prototypes-fail
[altium]: https://resources.altium.com/p/fragmented-feedback-loops
[pcdf]: https://www.circuitsassembly.com/ca/editorial/menu-features/42616-among-pcb-design-raises-are-up-benefits-are-down-and-deadlines-don-t-budge.html
[ritchey]: https://iconnect007.com/article/125829/lee-ritchey-on-reducing-respins-by-one/125832/design
[single]: https://iconnect007.com/article/125926/cutting-respins-journey-to-the-singlespin-pcb/125929/design
[lime]: https://github.com/OLIMEX/OLINUXINO/blob/master/HARDWARE/A20-OLinuXino-LIME/A10-A20-OLinuXino-LIME_revision.txt
[lime2]: https://github.com/OLIMEX/OLINUXINO/blob/master/HARDWARE/A20-OLinuXino-LIME2/hardware_revision_changes_log.txt
[micro]: https://github.com/OLIMEX/OLINUXINO/blob/master/HARDWARE/A20-OLinuXino-MICRO/REVISION-CHANGES.txt
[atri]: https://www.phys.hawaii.edu/~idlab/taskAndSchedule/ARA/ATRI_revB_overview.pdf
[cmm2]: https://github.com/Manawyrm/CMM2-JLC/blob/master/README.md
[hackrf]: https://hackrf.readthedocs.io/en/latest/list_of_hardware_revisions.html
[ab967]: https://files.resources.altium.com/sites/default/files/uberflip_docs/file_967.pdf
[optimum]: https://www.optimumdesign.com/blogs-and-articles/pcb-layout-price/
[normal]: https://blogs.sw.siemens.com/valor-dfm-solutions/2024/03/05/are-you-normal/
[lin]: https://people.eecs.berkeley.edu/~bjoern/papers/lin-beyond-chi2019.pdf
[omni]: https://omnipwb.com/avoid-holds-for-common-data-package-errors/
[avnet]: https://www.cnx-software.com/2022/03/20/avnet-survey-shows-chip-shortage-impacts-most-designs-increases-engineers-workload/
[avnet23]: https://www.eejournal.com/industry_news/avnet-insights-survey-shows-engineers-have-reached-a-turning-point/
[emc]: https://www.militaryaerospace.com/home/article/55401066/reducing-emc-qualification-risk-in-aerospace-and-defense-electronics
[west]: https://westlakesys.com/articles/ai-designed-pcb-review-case-study/
[west2]: https://westlakesys.com/articles/ai-pcb-review-misses/
[bis]: https://www.bis.gov/media/documents/dmsms-cost-metrics-report-2015-final.pdf
[chk]: https://github.com/azonenberg/pcb-checklist/blob/master/schematic-checklist.md
[nasa]: https://ntrs.nasa.gov/citations/20040086890
[btp]: https://www.microsoft.com/en-us/research/uploads/prod/2020/03/Paper632_Beyond-the-Prototype.pdf
[hwe]: https://arxiv.org/html/2603.18102
[hn1]: https://news.ycombinator.com/item?id=39269312
[hn2]: https://news.ycombinator.com/item?id=39271009
[drill]: https://hackaday.com/2019/12/27/drill-thrice-solder-once
[emb]: https://bytebucket.org/HR_ELEKTRO/ems31/wiki/Documenten/Aspencore_2023_Embedded_Markets_Study.pdf?rev=e5acdcb84f9732645b3a452894415c10e84b0162
