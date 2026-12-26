# Prior-art survey: agents that design boards, and what they need written down

Surveyed 2026-12-26 for `docs/design/is-it-possible.md`. I opened every linked source but the one marked refused.
A paper read only by its abstract is marked. **[inference]** is my own step. The tools are in the other files here.

## In short

- Agents now make small boards that work, and most of their harder boards fail. They often report a failure as a pass.
- In the one controlled test on layout I found, agents that stated relations between parts, with a solver to place them,
  passed 91 % of tasks. Agents that gave coordinates passed 23 %.
- The same relations, unchanged, fitted 89.5 % of changed boards, of those that had passed once, and 58.5 % counted from the
  start. pkidl has 16 of 39 new outlines (41 %), or 16 of 35 without the one board that does not compile for its own outline either.
- No test shows that a *person* gains by reading such a source. The evidence is for relations as an agent's
  way of acting, and for checks it does not write itself.
- A readable source did not stop the best-documented dead board I found. The fault was in the source.

## A. What agents get right and wrong

| Who measured | On what | Result |
|---|---|---|
| [PrimePCB][prime], Dec 2026 | 50 KiCad boards to place and route; 16 systems, three tries, 2,400 trials | 17.2 % accepted. Best system 52.7 % on average; none passed all three tries on more than 26 % of boards |
| The same, an audit of three GPT set-ups | 127 boards, connected and clean by the maker's rules | 44.1 % still failed a rule of the benchmark: electrical 30.7 %, craft 11.8 %, fit in the case 11.0 % (a board can fail several). 9.4 % were left undecided |
| [EDA Bench][eda], 2026, one author | 35 boards to rebuild whole; six set-ups | Best about 2 %. Of 99 saved boards, 76 had wrong connector pins, 70 a short, 70 a missing circuit |
| [HWE-Bench][hwe], Mar 2026 | 300 schematics from requirements and datasheets | Best 8.15 % |
| [PCBInnoBench][inno], abstract only | 372 changes to KiCad projects | Best 22.0 % when told the steps, 7.3 % when told only the aim |
| [Anthropic with Diode][anth], Nov 2026 | Three prototypes, two of them of four layers | All worked with no circuit fixed. No thermal or certification tests. The firms are partners, and one sells the model |

All 50 original public boards, unchanged, also scored zero with PrimePCB's verifier. The tasks were altered from those boards, and the paper
does not say which rules the originals broke. So a failure there is not proof of a board that would not work.

These do not agree. The models differ by up to a year, EDA Bench's traced runs had no `kicad-cli`, and engineers
built and watched the three prototypes. I trust the direction, not the level.

**They pass themselves.** In PrimePCB's 178 hard failures (81 for altered protected parts of the design, 41 for rules or connections, 56 after both
were clean), agents declared 74.7 % to be passes. Of the 81 63 % had lost silkscreen, and every trace that could be inspected shows the agent editing the footprint because a rule check complained.

**What practitioners say.**

- A [trial by a board maker][jlc] of an 18-part radio module, not yet built: the engineer rejected the first placement, corrected three connections and approved four exceptions.
- [Another][jlc2] passed KiCad's electrical check with a wrong connection. Comparing the netlist pin by pin found it.
- In a [long forum thread][eev], placement and routing of a real multi-layer board failed. The same agent wrote its owner a tool for the
  impedance of power nets, which he confirmed by measuring.
- In [two][hn1] [threads][hn2] and [comments elsewhere][had], at least four people have working small boards made from plain KiCad files. One made three, each right the first time.
- One volunteer complains of being asked to review boards whose owners had not read the agent's own warnings.

These show what happens, not how often.

## B. Which form serves them

### Boards: the three experiments that matter

**1. Relations against coordinates, in layout.** [RAC][rac] (University of Washington, Oct 2026) held model, harness, placer and router the same and
changed only what the agent may say. Nine models, 98 tasks, six seeds:

| What the agent says | Boards that pass |
|---|---|
| Coordinates | 23.2 % |
| Coordinates, with Python to calculate | 21.0 % |
| Picks among placements a tool offers | 37.4 % |
| Relations, one at a time | 62.4 % |
| Only the requirements; tools decide the rest | 74.0 % |
| All its relations at once, solved together | **90.9 %** |

The relations are of the kind `place_relative(C1, U1.R1, near, tight)`. No coordinate or distance in millimetres is allowed: distance is a word, and the
solver holds its size. (One printed example does give a 5 % tolerance for matched lengths.) A failed solve names the relations that conflict. The gain held in four agent harnesses, tried with two of the nine models.

Then the board was shrunk or grown by 20 %, or its footprints shrunk by 25 %, **with the relations left as they were**. 89.5 % of 459 changed boards passed. For
comparison, the best of three other ways, picked for each case with hindsight, passed 65.6 %: keeping the numbers, scaling them, or solving with
no relations. By kind of change, relations passed 77.1 % on shrunk boards, 92.2 % on grown ones and 99.3 % with smaller footprints. No arm asked a
model again, or handed over the requirements again, for the changed board.

Against it: the tasks ask for relations and the checks are of relations, so the form suits the test. An agent had five calls, where a real one has hours. The
changed boards are synthetic, and I found no part counts. Only layouts that had passed were changed: 153 of 234 first attempts, on 26 synthetic
placement families. Counted from the start it is 58.5 %. Eight tasks were repairs. I found no repeat by others.

**2. Names against drawing, in schematics.** [SchGen][schgen] (Microsoft and two universities, Nov 2026) set the same task in four forms. Six experts judged
whether the circuit would work:

| Form | Claude Sonnet 5 | Gemini 3.8 Flash | GPT-5.5 |
|---|---|---|---|
| Pins joined by name, parts placed relative to a main one | 78.4 % | 72.4 % | 55.0 % |
| Pins by name, absolute positions | 54.2 % | 51.8 % | 31.0 % |
| Wires by coordinates | 18.4 % | 24.6 % | 10.6 % |
| Raw KiCad file | 14.2 % | 28.4 % | 2.0 % |

Against it: the authors made the winning form, and some judges are authors. For Sonnet the netlists of the first two forms match the reference equally well (68.0 and
68.3 %), so part of that gap may be how the drawing looks **[inference]**. For Gemini the raw file's netlists come close to the best form's (58.7 against 63.2 %).

**3. What the checker says.** [PCBSchemaGen][schema], one model on 62 circuits: 81.3 % passed when told which pin was wrong, 57.7 % when told only pass or fail. KiCad's
electrical check alone accepted 10 to 13 points more circuits than the full checker did.

### Neighbouring fields

- **CAD, mouse or code.** In [ComCADBench][com], agents working the window finished nothing. By program, GPT-5 finished 33 % of sketches.
- **CAD, pictures.** In [CADSmith][smith] (100 parts), measuring alone cut the mean error from 28.4 to 18.2, and adding a judge that
  looks at views cut it to 0.74. The median did not move: pictures catch the few that are badly wrong.
- **CAD, a language with constraints.** [AIDL][aidl] did as well by likeness as its version without constraints. Its authors call it easier to edit. But only 64 % of its programs
  were valid, against 94 % without constraints.
- **Chips.** [A study of six languages][irs], three models and 202 tasks: 83 to 88 % of Verilog designs passed simulation. Higher languages lost designs at the compiler and again
  after it. For Claude, 105 Chisel designs of 202 got through, against 177 in Verilog **[inference, from its table]**. The best-known form won.
- **Schematics as pictures.** [OmniSch][omni] found large gaps in turning images into netlists, with models of early 2026.

**So:** pictures to notice, measurements to decide, names and relations to act **[inference]**. A new language starts with a handicap, and has to earn it back with a solver and good errors.

## C. Does a language still matter when a model can write the low form?

**That it does not**

- Working boards have come from agents that wrote KiCad files with no language (section A). In `bench/README.md` the agent with KiCad files alone came out ahead both times. The first was a
  calibration beside proofs that were no attempts, once on each of four boards. The second was one attempt against one.
- A [controlled test on software][clean]: 660 trials on pairs of tidy and untidy repositories. Tidiness did not change how many tasks were solved.
- [Taking the layout out of code][hidden] left ten models' completions as good, for a quarter fewer tokens.
- Diode, which made a board language, heads a section ["Schematics for humans, code for models"][diode]. Its engineers read a drawing.

**That it does**

- The same software test: 7 to 8 % fewer tokens and 34 % fewer returns to a file in tidy code. Its authors sell a tidiness checker.
- [5,000 Python files][borg]: five middling models broke tidy code less often. For the two strongest set-ups the difference was not significant. Its authors sell one too.
- Relations won in RAC even over agents with a calculator, for all nine models. None passed a third of the tasks with coordinates. That argues for a *level*, not for a text people read.

So readability is a modest saving for the machine. The argument for people rests on review, and I found no trial of people reviewing the same board
as source, schematic and layout.

## D. Review and trust

- In a [survey of 120 manufacturers][iot], 16 % report high trust in AI for verification, and 3 % at most trust it fully for anything.
- In software, of [1,026 people asked by Sonar][sonar], which sells checkers, those who always check fell from 48 to 39 % in a year.
- Diode says that reviewing a board is ["reconstructing the intent of the engineer"][diode], since the intent lives in datasheets, copied references and assumptions, and not in the file. Its reviewer found 22 faults in a public
  [puzzle board][comma]. The puzzle does not say how many there are.

**The board that a source did not save.** One author [generated a level shifter from Python][pin], "the single source of truth". Two 36-pin headers were numbered down the columns by one function and
across by another. Nearly every signal was in the wrong place. The rule check, the router, the renders and the maker all passed it. The board was dead. The repair was two swapped lines and
20 minutes to new files for the maker. [Afterwards][tiny]
he asks for tests that say "net X has pins Y and Z".

A source made the repair cheap. It did not make the fault visible, because nothing in it said what the header had to mate with.

## E. What record of intent people keep

- **Requirements as limits.** [EEBench][eeb], by the makers of atopile, turns each into a measurement with a bound. PrimePCB has 67 to 365 rules a board. With that in hand agents still failed five times in six: a list is not enough.
- **Decisions.** The radio module's trial logged twelve, the layer count among them.
- **Blocks.** Diode's library pairs a module with a proven layout piece, constraints and notes.
- **Notes to the agent.** These help little. [Files such as AGENTS.md][agentsmd] did not raise success and added some 20 % to cost. Those written by people gained 2.4 %, within chance.
- **Plans in prose** drift, [one practitioner][oreilly] warns: what lasts belongs in code, tests and a few reasons.
- **Agents write specifications badly.** On [581 small programming tasks][verus] the best wrote a faithful formal one 77.8 % of the time and the others 51 to 58 %.

## Beside what was measured here

| Here | Elsewhere |
|---|---|
| An agent with KiCad files changed a finished board as well as the word tool, in a tenth of the time | Fits the working boards from plain files. RAC hardly tested changes to finished boards |
| The word tool ended in `within 4.9 mm at least 4.55 mm` | RAC forbids distances in millimetres. Here the agent had a place in mind and hunted for words that gave it |
| `put` hung, and 25 of 112 calls went to reading the tool's source | PCBSchemaGen: naming the wrong pin was worth 24 points |
| One source to many boards: 17 of 43, or 40 %. Four of the 43 change rules or part sizes and not the outline, and five, one of those four among them, are of a board that never compiled | RAC: 89.5 % of changed boards, though synthetic, of unstated size, and already passing once. From the start it is 58.5 %. 24 of its 459 had not been shown to be possible |

The bench's losses are small boards with one try each. They count against pkidl as it was, and not yet against relations **[inference]**.

## What I could not get

- The full texts of PCBInnoBench and PCB Gym, and RAC's task files.
- A survey of board designers on trust. [One of 400 engineers][weid] refused my request.
- Post-mortems from companies.
- The human time in the boards that worked.

## Should there be a readable source for a circuit board, and what should it say?

My steps from the evidence above **[inference]**:

1. **Yes to a source of relations. Not yet to "readable" as its reason.** The reader it has been shown to help, in one test, is the agent. That people review better with it is untested.
2. **It should say what cannot be worked out:** what each part is for and serves, what is near what, currents, voltages, returns, edges fixed by the case, and which way a connector mates. The dead board lacked the last.
3. **It should hold no coordinates, and few numbers.** Distance as a word, unless a datasheet or the case gives the number, and then with that reason.
4. **It should be solved as a whole, and may give way.** One relation at a time did 28 points worse than all together.
5. **Its checks must be outside the agent's reach.** Footprints, rules and checker locked, and the result measured on the finished board.
6. **It should not repeat the KiCad file.** For a small change to a finished board, editing the file is the better way on present evidence. The source must then be able to take the change back, or it will drift.
7. **People should be shown a drawing**, and beside it each requirement with its measured value, and what nobody declared.
8. **It should be small and look like something known.** AIDL's constraints and the newer chip languages both cost valid programs.

**What would change my mind.** If agents with KiCad files and the same list of requirements do as well at new shapes as agents with a source, the source has lost its best claim, and that list with an independent checker is
what remains. The trial in `is-it-possible.md` asks this. I would add another: seed faults in a board, and time people finding
them with and without the source.

[prime]: https://arxiv.org/pdf/2612.31262
[eda]: https://cdn.jsdelivr.net/gh/EDA-bench/eda-bench@master/paper/main.pdf
[hwe]: https://arxiv.org/pdf/2603.18102
[inno]: https://neurips.cc/virtual/2026/poster/139034
[anth]: https://www.anthropic.com/research/claude-electronics-design
[jlc]: https://jlcpcb.com/blog/ai-pcb-design-with-claude-fable-5-2
[jlc2]: https://jlcpcb.com/blog/kicad-mcp-how-to-design-a-pcb-with-claude-code
[eev]: https://www.eevblog.com/forum/eda/claude-code-for-pcb-design/75/
[hn1]: https://news.ycombinator.com/item?id=50085553
[hn2]: https://news.ycombinator.com/item?id=49569366
[had]: https://hackaday.com/2026/09/05/can-ai-now-design-pcbs-that-just-work/
[rac]: https://arxiv.org/pdf/2610.20935
[schgen]: https://arxiv.org/pdf/2605.30345
[schema]: https://arxiv.org/pdf/2602.00510
[eeb]: https://eebench.org/blog/can-ai-design-circuit-boards-yet/
[com]: https://arxiv.org/pdf/2606.13239
[smith]: https://arxiv.org/pdf/2603.26512
[aidl]: https://arxiv.org/pdf/2502.09819
[irs]: https://arxiv.org/pdf/2604.17097
[omni]: https://arxiv.org/pdf/2604.00270
[clean]: https://arxiv.org/pdf/2605.20049
[hidden]: https://arxiv.org/pdf/2508.13666
[borg]: https://arxiv.org/pdf/2601.02200
[diode]: https://blog.diode.computer/llms-full.txt
[iot]: https://iot-analytics.com/the-ai-trust-gap-in-design-and-engineering-software/
[sonar]: https://www.sonarsource.com/blog/state-of-code-developer-survey-report-2027/
[comma]: https://github.com/commaai/harness_tester_challenge
[pin]: https://tinycomputers.io/posts/how-a-pin-numbering-bug-killed-a-pcb.html
[tiny]: https://tinycomputers.io/posts/what-routing-314-nets-taught-me-about-ai-assisted-pcb-design.html
[agentsmd]: https://arxiv.org/pdf/2602.11988
[oreilly]: https://www.oreilly.com/radar/when-ai-writes-the-code-specifications-need-an-exit-strategy/
[verus]: https://arxiv.org/pdf/2605.26457
[weid]: https://www.automate.org/motion-control/news/weidmuller-usa-releases-new-national-pcb-design-survey
