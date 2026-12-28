# Prior-art survey: automated layout, and sign-off

Surveyed 2026-12-22 for `docs/design/compiler.md`. A linked source was opened, unless it is marked.
**[unverified]** is a claim whose source I did not open, or that I recall. Sizes in lines are my estimates.

## In short

- Public routers finish small boards. On boards of more than 100 pads the best rate I found of
  connected boards with no rule broken is about half.
- A board can pass every rule and be electrically wrong. The best router I found published
  splits a USB pair and counts all 55 connections as made.
- Sign-off can be trusted for what the source declares. What nobody declared has to be
  reported as not checked.
- pkidl's sign-off lacks four things: voltage drop through pours, return paths, loops, and a list of
  what was not checked.

## A. Automated placement and routing

### Research

| Work | Works in | Result, measured by its authors | What it does not do |
|---|---|---|---|
| [Cypress][cypress], placement, 2025 | Continuous positions; costs for wire length, density and net crossings; GPU | 10 boards cut from commercial designs, all then fully routed by Freerouting | Critical parts, power, heat. Its large boards (5,118 parts and up) are private and not compared with a person's |
| [NS-Place][nsplace], placement, 2022 | Pushes the hulls of nets apart, then a mixed-integer program removes overlaps | 14 boards: up to 25 % less wire, 50 % fewer vias. In Cypress's test it timed out on 8 of 10 | Scale |
| [PCBWorld][pcbworld], reinforcement learning, 2026 | KiCad's own routing moves, no grid | Clean boards, best of 5 tries: 0.94 to 31 pads, 0.45 to 100, 0.02 above. Freerouting: 0.80, 0.76, 0.48 | Placement, pours, intent |
| [CADET][cadet], routing learnt from examples, 2026 | 100,000 synthetic routed boards | 67.2 % of real two-layer boards of 31 to 100 pads clean, about Freerouting's rate | The same |
| [PCBRouteAgent][routeagent], a language model plans, KiCad's router lays, 2026 | A plan of order, layers, corridors and via regions | Clean: 94.9 % of small, 10 of 10 medium, 4 of 10 large | Pairs, returns |
| [Fang and others][lenmatch], length matching, 2024 | Meanders at any angle, by dynamic programming | Five groups: mean error 1.3 to 3.3 %, Allegro 5.1 to 14.2 % | Finding the route; delay |
| [Liao and others][plane], power planes, 2022 | A genetic search over a small network that divides a layer | 129 problems from one board: no worse than A* in 71 % | It minimises islands. Voltage drop is future work |
| Bus planning by integer programming, 2013 | Buses, escape and layers together | 97.4 % of over 7,000 nets, an industrial tool 84.7 % **[unverified]** | |

I found no differentiable router for boards, and no open method that places and routes together at
the size of a real product.

### Language models

- [PCB Gym][gym] (2026, abstract only) has them place and route boards of 2 to 12 layers. 32.1 % of tries were
  connected and rule-clean, and they often routed power like a signal.
- [PCBInnoBench][inno] (2026, abstract only) has 372 tasks of changing a KiCad project. The best passed 22.0 %
  with guidance, 7.3 % without.
- [Quilter reviewed eight public tests][qeight] of one model, and sells a rival. Where the boards
  are described they are small, and none states the hours of human work after.
- [Quilter's own test][qaltium], on an 8-layer module with its parts placed: 98.1 % connected after
  62 hours. Tracks ran on ground layers, and memory timing failed.

### Commercial tools

| Tool | What the vendor says | Independent evidence |
|---|---|---|
| Quilter | [Its limits][qdocs]: under 5,000 pins, 20 % pin density, 6 GHz, 48 V, 10 A. [A two-board computer][qclean] of 843 parts took 27 h by machine and 38.5 h of cleanup, against 428 h estimated by hand. The cleanup was larger pours, length tuning and moved parts. On the module, [placement and part of the fanout][qaltium] were given | NVIDIA and Cornell ran the April 2024 release on [ten small boards][cypress]: nine fully routed, one failed. [An EMC engineer][qemi] measured lower emissions than from a reference build in a TEM cell, on cleaned-up boards; Quilter published it |
| DeepPCB | [On three open boards][deeppcb] it completed 97.3 %, Quilter 87.7 %. A rival's test, on public boards | [One engineer's trial][eev] in 2023 on a simple two-layer board: poor |
| Flux | [It routes][flux] from nets, stack-up and rules, and reports what is open. No limits are given | None found |
| Cadence Allegro X AI | Places, pours planes, routes; a customer's placement fell from three days to 75 minutes **[unverified]** | [Cypress's authors][cypress] say it searches by Monte Carlo and is held to smaller designs |
| Siemens | [Fuse][siemens], March 2026: an agent that drives its tools | None found |
| Zuken | [Suggestions][zuken] for placement and paths, with an engineer deciding | None found |

Quilter's documents matter most to pkidl: its checks are the nearest thing to a public list of
sign-off rules. A requirement nobody states is [treated as a generic signal][qdocs], and a power net
nobody describes is taken as 200 or 500 mA.

## B. Sign-off

| Property | Accepted method | Open implementation | How far to trust it | What must be declared |
|---|---|---|---|---|
| Connection, clearance | Geometry | KiCad | Fully, for the rules that are on | Net classes, process |
| Current capacity | IPC-2152 charts | pkidl; [KiCad's calculator][kicalc] uses IPC-2221 | A screen, not a temperature. See below | Current per path, allowed rise, copper weight |
| Voltage drop | Laplace's equation on the copper | [padne][padne] | Well: simple physics. Copper thickness and plating are the error | Sources, sinks, allowed drop |
| Return path, plane splits | Is there reference copper under the track, and a way between planes at each via | [EMF Inspector][emf], a preprint tried on one made-up board | The gap is a fact. The harm is a judgement | Each signal's reference net; which signals are fast |
| Loop area | Area between a current's way out and back | A rule in EMF Inspector | Good for ranking. Absolute emission, no | The parts round the loop, in order |
| Decoupling | Inductance of the way from pin to capacitor | The same | Good on two layers. [With close planes, place matters much less][altdec] | Which capacitor serves which pin; stack-up |
| Crosstalk | Length side by side, gap, height; then a coupled-line model | The same, by spacing alone | A screen | Aggressors, victims, rise time |
| Impedance | [Hammerstad and Jensen's formulas][qucs], or a field solver | [gerber2ems][g2e], with some measured examples | Formulas well over an unbroken plane; not at gaps or connectors | Target, tolerance, stack-up, the pair |
| Skew | Length or delay | [KiCad][kicad] | Well, by delay | The group and its limit |
| Creepage | Shortest way over the surface | [KiCad][kicad] | The distance, well. The needed distance comes from a safety standard | Working voltage, pollution degree, material, insulation class |
| Temperature | Conduction plus cooling | [KiTherm][kitherm], early; [Copper Thermal][kct], which claims ±30 %, not validated | Poor until measured | Watts per part, air, mounting |
| EMC | Rules, or a bound on emissions | EMF Inspector states errors of [one to two orders of magnitude][emf] | A review list. Never a pass | Clocks, edges, cables, enclosure |
| Making and assembly | The maker's limits | KiCad in part | Well, with the right limits | Maker, tier, assembly sides |

### Current and heat

Mike Jouppi, who led the IPC-2152 work, [says][jouppi]:

- The inner-layer chart of IPC-2221 is of traces taken off the board and heated in free air.
- IPC-2152 was tested in steady current, to about 20 A. Beyond that nobody knows which way it errs.
- Copper planes lower the rise a great deal. A 10 °C rise is therefore not a property of a
  track alone, and [the charts overstate it for most designs][jouppi2].
- IPC-2152 is a baseline to test a model against and not the answer. No shared test case exists
  for checking the solvers.

So a width by IPC-2152 is a good rule at a few amperes, and is not a promise of temperature.

### Returns and EMC

Bruce Archambeault of IBM [gives a way to work out][arch] the return current at a plane's edge:
at 30 times the track's height from the edge it is 40 dB below the track's own current, and at 300
times another 20 dB lower. So the rule needs a margin, in heights.

[Two EMC engineers reviewed rule checkers in 2019][centola]. Running every rule gives hundreds of
violations, many false, and most tools tell nets by their names. Declared intent answers both.

A working board does not prove a return path. On Quilter's computer [a memory line ran over a hole
in the ground plane][qemi]. It boots, its emissions were low, and only a signal-integrity review
after layout found it.

The fabricator [raised 58 findings][qdfm] on those boards. Ten touched the design, most of them a
misunderstanding about which process was ordered.

### Why engineers do not trust autorouters

- An editor with 26 years in the field [lists what designers tell him][shaugh]: it will not do what
  I want, setting it up takes as long as routing, cleanup takes longer, I do not trust it, it is ugly.
  He has met about 25 who use one regularly.
- Quilter, a seller, says [connection is the wrong measure][qauto]: a board can pass and have broken
  returns, poor impedance or coupling.

These are opinions; I found no controlled survey. Sign-off answers only the last. Control, setup time,
cleanup and looks need answers of their own.

## Guarantees

**Realistic now.** Connected; KiCad's rules hold; every declared path is wide enough by a named rule;
declared part distances hold; creepage of a stated distance, by writing KiCad's rule; and
nothing declared is left unreported.

**Later, each with its own test.** Voltage drop and current density through pours. No declared
signal crosses a gap in its reference, and each layer change has a return via near. Loop size
under a stated limit. Pair gap, skew and impedance over a plane. Then copper temperature with a
stated error, once boards have been measured.

**Not at all.** That a board passes EMC tests. That it is safe. Junction temperatures without the
enclosure. Signals of many gigahertz without a field solver and measurement. That the circuit is
right. That nothing undeclared is wrong.

The promise should read: *these declared properties hold, by these methods, within these errors; these
nets have nothing declared*.

## What the IR must carry

| Level | To add |
|---|---|
| 1 Design | Current per path: steady, peak, frequency. Allowed drop and rise. The return net of each signal and path. Edge time or "slow". Pairs, groups and their limits. Loops as ordered parts. Capacitor to pin. Voltages between nets. Watts per part. Stack-up and maker's tier. A reason and its source for each |
| 2 Floorplan | Which loops each arrangement serves; isolation regions; order by current flow |
| 3 Topology | For each stretch: its reference region, and where the return changes plane with it. Pairs as one thing. Loops as cycles. Which pads a pour joins, and what may cut it. Width as a *demand*, so that room can be judged |
| 4 Geometry | Which statement each piece of copper was made for |
| Sign-off | For each statement: method, value, limit, margin, error, and pass, fail or not checked |

## A fair benchmark

1. **Routing alone:** PCBWorld's real boards and its scorer, against Freerouting. Report each size,
   the first try as well as the best, and the time.
2. **Placement alone:** Cypress's ten public boards.
3. **Changing a board:** pkidl's own benchmark is the right kind, and PCBInnoBench is the nearest
   to it. I did not find whether its files are public.
4. **The checks:** take good boards and break one thing: slit a plane, thin a pour, move a
   capacitor, split a pair. Count faults missed and false alarms. I found no public set of this kind,
   and it is the test that trust rests on.
5. **The physics:** a few made boards, measured for drop and temperature.

Count human minutes, and all tries. All fifteen
corpus boards came from PCBench, as PCBWorld's do, so they are not held out. PCBench is mostly
simple: 1,064 of its 1,194 records are two-layer. It cannot test high speed.

## What can be reused

Taken as ideas, to be written again on numpy and shapely. I opened no source files of other projects: only
papers, documentation, READMEs, licence files and PCBench's metadata. In pkidl I read module
descriptions.

| Thing | What to take | Rewrite it from | Ours, lines | Licence, state |
|---|---|---|---|---|
| Sheet solver, as [padne][padne] | Voltage and current density over tracks, vias and pours as one sheet network | Laplace's equation on a grid or triangles, any finite-element text | 300 to 400 | GPL-3.0; v0.3, 2026-05; Python |
| Copper heating, as [Copper Thermal][kct] | The same mesh again, with heat spread and surface loss; calibration on a test coupon | Heat equation; IPC-2152 as baseline | 200 more | Apache-2.0 by its author's post |
| Return-path rules, as [Quilter's checks][qdocs] | Reference copper under each track; distance to a return via; fraction of a net out of width | Those documents; [Archambeault][arch] for margins | 250 | Closed product |
| Plane inductance | A number for a return in place of yes or no | [Holloway and Kuester, NTIA 98-344][ntia] | 300 | Public report, 1997 |
| Impedance | Closed formulas for single and coupled tracks | [Qucs technical papers][qucs]; Hammerstad and Jensen, 1980 | 150 | Not read |
| Creepage | Nothing: write KiCad's rule and read its answer | [KiCad's manual][kicad] | 40 | KiCad is GPL **[unverified]** |
| Placement cost, [Cypress][cypress] | A smooth count of net crossings, with turn as a variable | The paper | 500 to 800 | Apache-2.0; last push 2026-03; C++ |
| Plan and repair, [PCBRouteAgent][routeagent] | A failed connection reports how far it got and what blocked it; only that part of the plan changes | The paper | 300 | BSD-3-Clause; 2026-11; Python |
| Length matching, [Fang][lenmatch] | Meanders within the free region; a pair handled as one | The paper | 400 | No code seen |
| Pour shapes, [Liao][plane] | Little. I would divide a layer by the voltage solution | Sheet solver above | 300 | No code seen |
| Boards, [PCBWorld][pcbworldrepo] | 679 boards, three sizes, the scorer's measures | The paper | 150 | Code BSD-3-Clause, its engine GPLv3; boards keep their own. 2026-12 |
| Boards, [PCBench][pcbench] | The wider pool | Its README | None | Repository MIT. 612 of 1,194 records state no licence for the board. 2024-01 |
| Placement boards, Cypress | Ten problems | The paper | 100 | As above |

A sparse solver is the one thing numpy lacks. Conjugate gradients are about 50 lines, so I would add
no library. A full-wave field solver is not reasonable to write. Use
[openEMS][openems] (GPL-3.0; v0.37.0, 2026-10; C++) through gerber2ems (Apache-2.0; 2026-12) to check
ours in tests, padne for the sheet solver, and [Freerouting][freerouting] (GPL-3.0; v2.6.0,
2026-11; Java) as the bar for routing.

**Patents I came across**, as Google Patents shows them. [US 11,599,699][p1], Cadence, active: a learning
agent that places parts, vias and routes. [US 12,223,248][p2], Cadence, active: genetic placement scored
by a router. [US 10,546,089][p3], IBM, expired for fees: growing a power plane from source and sink.
[US 12,717,990][p4], AMD and ATI, active: board shapes made from a chip package's networks. I made no search.

**Checks in `src/pkidl` that something better already does:**

- `fill.py`, once KiCad is there. Its model of KiCad's fill has by its own account been wrong the
  unsafe way five times. Keep it for before routing. KiCad's own fill should be the only judge.
- `paths.py`'s resistance. It leaves pours out, where most of the current goes. A sheet solver
  replaces it.
- `neck.py` is sound, and KiCad's connection-width rule does not do its job. But a neck 1 mm long
  is not a track 50 mm long, so holding it to a track's IPC width is too strict. Keep it to
  say *where*, and let current density say *whether*.
- For return paths, creepage, crosstalk and impedance there is no check, so nothing is duplicated.

**For me to decide:**

- Whether PCBench or PCBWorld boards go in this public repository, when about half of PCBench's
  records state no licence.
- Whether GPL-3.0 programs (padne, openEMS) are run in the tests.
- Whether US 12,717,990 bears on making pours from a net's demands. I read only the start of its claims.

## What this says of `compiler.md`

**Supports**

- A level between placement and coordinates. In PCBRouteAgent the same track-layer finished none of ten
  medium boards from a scripted plan, and all ten once the plan was revised by a model. That is
  evidence for deciding at level 3. Its plan has boxes in millimetres, so it says
  nothing for a level with no coordinates.
- A step that fails and says why. That feedback is what the revision used.

**Contradicts**

- "Sign-off: KiCad finds no error, nothing is unconnected, and each current has its copper." That
  passes a split USB pair and a signal over a hole. It is not enough for "trusted without
  looking at each trace".
- A one-way road down. Whether a placement is good is known only by routing it. The
  document says a step stops, and not who changes the level above, or how often.
- That a changed width remakes only geometry. Sign-off has to be run again on the whole board, since a wider track can
  cut a plane elsewhere.
- Level 4 as "nobody's opinion". Much of the cleanup on Quilter's boards was engineers wanting more copper.
  That margin has to be a stated number.

**Missing**

- Stack-up and maker's tier, at level 1.
- Returns, loops and pairs, at any level.
- What was *not* declared, as an output.
- Proof of the checker itself: seeded faults and measured boards.
- For blocks: a proven supply is proven on one stack-up. Its loops and heat have to be checked again
  on each board.

I would add one condition to the experiment: every signal's return, before and after, is as whole
as it was. It tests whether level 3 carries enough.

## What I could not get

- IPC-2221, IPC-2152 and the safety standards. They are sold.
- Hubing's papers on rule checking and decoupling: the site's certificate failed, and a mirror
  refused. The decoupling result is from Altium's account of it.
- Articles on return-current spread at InCompliance, and papers at MDPI and Illinois: refused.
- The full texts of PCB Gym and PCBInnoBench; Cadence's current documentation.

[cypress]: https://www.csl.cornell.edu/~zhiruz/pdfs/cypress-ispd2025.pdf
[nsplace]: https://arxiv.org/pdf/2210.14259
[pcbworld]: https://arxiv.org/pdf/2607.05915
[pcbworldrepo]: https://github.com/LGAI-Research/PCBWorld
[cadet]: https://arxiv.org/pdf/2611.16913
[routeagent]: https://arxiv.org/pdf/2611.08175
[lenmatch]: https://arxiv.org/pdf/2407.19195
[plane]: https://arxiv.org/pdf/2210.16314
[gym]: https://neurips.cc/virtual/2026/161602
[inno]: https://neurips.cc/virtual/2026/poster/139034
[pcbench]: https://github.com/PCBench/PCBench
[qeight]: https://www.quilter.ai/blog/gpt-6-astra-pcb-test-results
[qaltium]: https://www.quilter.ai/blog/gpt-6-astra-altium-pcb-routing-test
[qdocs]: https://docs.quilter.ai/llms-full.txt
[qclean]: https://www.quilter.ai/blog/cleaning-up-an-ai-designed-computer
[qemi]: https://www.quilter.ai/blog/ai-designed-pcb-emi-test-ken-wyatt
[qdfm]: https://www.quilter.ai/blog/ai-designed-motherboard-dfm-dfa-lessons
[qauto]: https://www.quilter.ai/blog/pcb-autorouter-was-the-right-idea
[deeppcb]: https://deeppcb.com/deeppcb-vs-quilter-open-source-routing-compared-2026/
[eev]: https://www.eevblog.com/forum/blog/eevblog-1535-deeppcb-ai-autorouting-tested!/msg4786184/
[flux]: https://docs.flux.ai/reference/route-with-flux.md
[siemens]: https://news.siemens.com/en-us/siemens-fuse-eda-ai-agent/
[zuken]: https://www.zuken.com/en/blog/ai-in-pcb-design-from-misconception-to-meaningful-assistance/
[kicad]: https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html
[kicalc]: https://docs.kicad.org/10.0/en/pcb_calculator/pcb_calculator.html
[padne]: https://github.com/atx/padne
[emf]: https://engrxiv.org/preprint/download/7226/11794/10133
[altdec]: https://resources.altium.com/p/when-does-decoupling-capacitor-location-matter-pcb
[qucs]: https://qucs.github.io/tech/node75.html
[g2e]: https://github.com/antmicro/gerber2ems
[openems]: https://github.com/thliebig/openEMS
[freerouting]: https://github.com/freerouting/freerouting
[kitherm]: https://forum.kicad.info/t/kitherm-pcb-thermal-simulation-tool/72766
[kct]: https://forum.kicad.info/t/new-plugin-kicad-copper-thermal/72454
[jouppi]: https://resources.altium.com/p/ipc-2221-vs-2152-truth-about-pcb-trace-current-ratings
[jouppi2]: https://iconnect007.com/article/148604/beyond-ipc2152-creating-technologyspecific-currentcarrying-capacity-design-charts-using-thermal-modeling/148601/flex
[arch]: https://ewh.ieee.org/soc/emcs/acstrial/newsletters/winter09/DesignTips.pdf
[centola]: https://r6.ieee.org/scv-emcs/wp-content/uploads/sites/111/032019Federico.pdf
[shaugh]: https://iconnect007.com/article/145666/the-shaughnessy-report-planning-your-best-route/145663/pcb
[ntia]: https://its.ntia.gov/publications/download/98-344.pdf
[p1]: https://patents.google.com/patent/US11599699B1/en
[p2]: https://patents.google.com/patent/US12223248B1/en
[p3]: https://patents.google.com/patent/US10546089B1/en
[p4]: https://patents.google.com/patent/US12717990B2/en
