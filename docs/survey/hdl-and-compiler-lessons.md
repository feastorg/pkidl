# What chip design and compilers say pkidl's architecture must be

Surveyed 2026-12-22 for `docs/design/compiler.md`. A linked claim is from a source I
opened. **[unverified]** is recalled, or seen only in a search result. **[inference]** is
my own step from the evidence.

## The answer

- The levels are right, and so is making geometry first. Chips automated from the bottom up.
- Limits were necessary and not enough. An independent check, reusable parts and room for
  hand work were needed as well.
- **Geometry made from topology alone will repeat the failure that was measured.** Every
  method I found for small late changes starts from the old layout.

## What moved chips off drawn layout

| When | What | What it rested on |
|---|---|---|
| 1977 | Scalable design rules, two pages long; the CIF exchange format ([Conway][conway]) | One worst-case length for all features |
| 1978 | Register-transfer models at Intel, first read back out of finished schematics ([Intel][intel]) | Clocking that let logic be judged apart from timing |
| 1979–81 | Silicon compilers ([Johannsen][joh]) | A fixed floorplan |
| 1982 on, 386 | Placed and routed standard cells for control logic; static timing ([Intel][intel]) | CMOS, which made fixed gates good enough |
| 1983–85 | Verilog, written for synthesis, fault simulation and simulation; sold with a fast simulator ([HOPL abstract][hopl]) | |
| 1986 on, 486 | Language to layout, for control logic only ([Intel][intel]) | A formal language, one cell library, timing models, place and route |
| 1988 | Design Compiler ([Semiconductor History Museum of Japan][shmj]) | A language already used for simulation |
| 1990 | Static timing and equivalence checking established; only "then" is synthesis in common use ([same][shmj]) | |

Three things follow.

**Place and route came before synthesis.** The language was compiled last, onto a layout
engine that worked. Intel's authors say cells in CMOS, a language and synthesis were all
three necessary, and no one of them was enough ([Intel][intel]).

**"Verilog began as a simulation language" is half true.** The HOPL abstract gives logic
synthesis as one of its first aims. What it gave users first was simulation: a reason to
write the source before anything could compile it. pkidl's source needs a use of its own
too, such as checking intent on a board drawn by hand **[inference]**.

**Trust came from checking, not from the generator.** Early synthesis gave larger and slower
circuits than people did ([museum][shmj]). Intel compared schematic with model on every
signal and clock, checked connectivity with a separate program, and later proved the two
equal ([Intel][intel]). Mead and Conway's critics were answered by chips: 82 projects from
124 designers, packaged 29 days after the deadline ([Conway][conway]).

### Was giving up freedom the key?

Supported. Intel's authors say "disciplined restrictions are essential in every
methodology", and list synchronous clocks, the language, the library and static CMOS. They
also record designers resisting each one. The library was among the most political jobs in
the company ([Intel][intel]).

It is not the whole reason:

- Silicon compilers had the strictest limits of all, and stalled.
- The limits got cheap. CMOS took away much of the gain from hand-sized gates
  ([Intel][intel]). Conway's answer to lost density was to race to the next process
  ([Conway][conway]). No such shrink pays for a wasteful board **[inference]**.
- Hand work stayed. On the 486 and the Pentium the datapath was drawn by hand beside
  synthesized control logic ([Intel][intel]). The compiler took the tedious part first.

## Silicon compilers

Bristle Blocks built one kind of chip, a datapath driven by outside microcode. Its user
says it was never meant for others ([Seiler][seiler]). Its author ranks silicon compilers
the most restrictive tool, gives area penalties from fixed floorplans, and notes that the
cell libraries must be redesigned for new rules ([Johannsen][joh]).

They did work: a 37,000-transistor MicroVAX chip is credited with taking seven months
([Wikipedia][wiki], citing the vendor). One [academic note][zhu], which calls itself
personal, says the companies vanished and the name gave way to synthesis, which optimises.

I found no primary account of why the companies failed. My reading **[inference]**: they
compiled a template and not a problem. A chip outside the template had no way in, and new
rules meant new cells. pkidl's like risk is a floorplan that only fits boards it has seen.

## What each format holds

| Format | Holds | Leaves out |
|---|---|---|
| Netlist | Parts and connections | Place |
| LEF ([5.8 manual][lef]) | Technology: layers, vias, spacing. Cells: outline, pins, blockages | What is inside a cell |
| Liberty | Pin-to-pin timing of each cell ([SkyWater][sky]) | Shape |
| SDC | Timing constraints, given beside the netlist ([OpenSTA][sta]) | How they are met |
| Route guides | The regions a net may use, between global and detailed routing ([OpenROAD][grt]) | Tracks |
| DEF ([5.8 manual][def]) | This design's places and wires, each with a status | Rules and cells |
| OpenDB | All of LEF and DEF, in one model ([Spyrou][odb]) | |
| OpenAccess | A shared database, needing a licence ([Spyrou][odb]); contents **[unverified]** | |

- **Rules, library, constraints and design are four inputs.** Only the last belongs to one
  design. A process design kit is the first two, from the foundry; SkyWater's abstract cell
  views are generated from the finished layout ([SkyWater][sky]).
- **Exchange files are not the working model.** By the 1990s tools spent longer reading and
  writing files than designing, and moved to one shared incremental database
  ([Spyrou][odb]).

### When a level guesses wrong

Synthesis had to guess wire lengths before placement. Feeding the real ones back gave
another netlist, another placement and other wires, with "no guarantee that this iterative
process will converge" ([Coudert][coudert]). His remedy is models that get more exact and
changes that get more local. The [counter-evidence][boese]: on real designs crude estimates
did about as well as none, and repair after placement gained most.

So a level needs an estimate of the one below, and a repair that is local.

## Small late changes

This is the part that matters most. The industry's name is engineering change order (ECO).

| Method | What it keeps | Result |
|---|---|---|
| Status on each object ([DEF][def]) | `PLACED` and `ROUTED` may be moved by tools; `FIXED` only by a person; `COVER` by nobody | The lock is in the data |
| Incremental global routing ([OpenROAD][grt]) | Routed nets hold their routes and room; only changed nets are routed | Overflow is an error by default |
| Named logic changes ([Ren and others][ren]) | Old gates stay fixed; new ones go in free space. Names are kept so that old and new can be matched | Logic changes 94% smaller on average than an earlier method |
| ECO-system ([Roy and Markov][roy]) | Works out which decisions could have given the old placement, keeps the good ones, places a region again only where they are bad | Average move 0.28% of the chip's half-perimeter on a resized netlist |
| Bump and refit ([Verma and Dutt][verma]) | Moves old nets sideways within their channels; topology and length are unchanged | 10 to 20 times faster than full rerouting; rip-up made ripped nets 9 to 14% longer |

The last was for FPGAs, whose tracks are discrete. It is still the nearest thing to
`compiler.md`'s level 3: hold the topology, shift the geometry.

An [overview from 2000][inc] says most routers and placers can be made incremental easily.
The hard part is choosing what to expose to them. It also asks for checkpoints. Roy and Markov add that an old layout can hold intent nobody wrote
down, so starting again loses it.

`bench/README.md` counts a track as kept only where its line, layer and width are the same.
A solver that gives one ideal shape for each topology may shift every track when an edge
moves, and score as badly as the autorouter with the topology intact **[inference]**.

## What compiler IRs teach

- **An IR is complete.** LLVM's is the only interface to its optimizer. GCC's reached back
  into the source tree, and Lattner names that as the thing LLVM avoided ([Lattner][aosa]).
- **Text in, text out.** In MLIR text holds everything memory does. A pass run alone gives
  what it gives in the pipeline, since there is no hidden state ([MLIR][mlir]). LLVM shrinks a
  failing input by itself because its IR is a file ([Lattner][aosa]).
- **Lower in small steps, and never raise.** Recovering structure once it is lost is
  "fragile" ([MLIR][mlir]). Reading topology from finished copper is just that: fit for
  import and for checking, not as the normal way to work **[inference]**.
- **Levels mix.** MLIR lets operations of several levels sit in one program. DEF holds routed
  and unrouted nets in one file. A board half lowered is normal.
- **Levels can be subsets.** [LLHD][llhd] has three, each a subset of the one above, for
  simulation, synthesis and netlist. It notes that no single level fits all needs.
- **Keep what and when apart.** [Calyx][calyx] holds structure and schedule in two linked
  languages, so that a pass can use both. For pkidl the pair is circuit and layout intent.
- **Side data is attached by name.** [FIRRTL][firrtl] puts source locations on statements,
  and annotations on named targets. CIRCT writes down [which names survive][circt].
- **Incremental means pure steps and stable names.** [rustc][rustc] records what each step
  read. It runs a step again only if an input's result changed, and stops where the new
  result hashes the same. Numbered ids broke this, so it uses paths. [Salsa][salsa] is the
  same idea as a library.

That last idea has a limit. If one step reads the whole board, any change runs it all again.
Dependencies help only when steps are per gap, net or region **[inference]**.

## Where the analogy breaks

Counts are from `corpus/t*/*/circuit.json`, 17 boards.

1. **There is no cell library.** Standard cells share a height so that rows can be made
   ([Intel][intel]). Corpus boards have 1.6 to 5 parts for each different footprint.
2. **They are small.** 8 to 100 parts, against 275,000 transistors in the 386
   ([Intel][intel]). Computing time is not the limit, and one bad choice is not averaged away.
3. **The largest net is an area.** Ground is the largest net on 16 of 17, with 7 to 30% of
   the connected pads. Digital routing guides describe paths.
4. **The return matters as much as the track.** A split in a plane sends return current
   round a large loop ([TI][ti]). A track's topology must name the copper it returns by.
5. **Width belongs to a branch, not a net.** On the Soft Power Switch a 2 A net also reaches
   pins 0.65 mm apart (`docs/design/path-widths.md`).
6. **There is no agreed sign-off.** One draft of that board passed KiCad's checks with its
   2 A return going through 0.15 to 0.3 mm of copper, where 0.507 mm was needed (same file).
7. **The outside is fixed first.** Connectors, holes and edges come from the enclosure, and
   the benchmark's changes start there.
8. **There is no single discipline like the clock**, which splits function from timing.
   Heat, current, noise and assembly meet in the same copper **[inference]**.

Points 3 to 6 are the limits pkidl still has to choose: a rule set small enough to teach.

## Requirements

| # | Requirement | Evidence |
|---|---|---|
| 1 | **Geometry takes the old geometry as an input,** and moves as little as it can. The same inputs, old layout included, give the same copper | All the ECO methods |
| 2 | **Each object has a status:** free, keep if possible, fixed by me, fixed from outside | DEF |
| 3 | **A failure widens step by step:** shift within gaps, then topology nearby, then floorplan nearby, then stop and report. Each widening is reported | Roy; Verma; Coudert |
| 4 | **Every object has a name from the design,** never a number or its order | rustc; Ren |
| 5 | **Steps are pure and small,** per gap, net or region, record what they read, and stop where the result is unchanged | rustc |
| 6 | **Each level has a verifier,** run after every pass, and text that reads back the same | MLIR; LLVM |
| 7 | **The check shares no code with the maker:** topology and circuit are read back from the final copper | Intel; museum |
| 8 | **One model, holding parts at different levels** | OpenDB; MLIR; DEF |
| 9 | **Manufacturer's rules are a separate input** | LEF; process kits |
| 10 | **Each level estimates the one below:** room in a gap before geometry, crowding before topology | Coudert; Boese |
| 11 | **Copper drawn by hand is legal,** kept, checked and counted | 486, Pentium |
| 12 | **Copper traces to its topology, requirement and source line** | MLIR; FIRRTL |
| 13 | **A block has an outside view:** outline, pins, currents, heat, blocked room | LEF; Liberty |
| 14 | **Pours, return paths and branch widths are in level 3** | Breaks 3 to 5 |

### What `compiler.md` has right

Separate levels, each checked. Geometry before language. Reading the topology back. Stopping
with a reason in the level's own words. Limits as the bargain.

### What it contradicts

- **"The same topology gives the same copper", and level 4 holding nothing "not made from the
  levels above".** Requirement 1 needs the old geometry too. As written, step 3 of the
  experiment could pass and the benchmark still be lost. I would add a condition: tracks away
  from the moved edge do not change.
- **"The levels above it stay as they are."** True only when the change fits. Chip flows
  looped because lower levels sent bad news up. Requirement 3 bounds that loop.
- **Level 4 "is nobody's opinion".** Hand work and locks were normal on the chips it cites.
- **"Proven blocks", with geometry made again on each board.** A cell is trusted because its
  layout is fixed and characterised. A block made again has to be proven again. Both kinds
  are wanted: frozen copper, and topology that is checked at each use.
- **Rules in level 1.** They stop one source from going to two manufacturers.

### What it does not have

Locks, stable names, estimates, a block's outside view, mixed levels, and return paths.

## What can be reused

The aim is our own version on numpy and shapely, written from published descriptions. I
read no source tree, only papers, manuals, documentation, licence files and repository
metadata. Some print short code samples; none is copied here. Sizes are my guesses, in lines
of Python. Licence and state are as of 2026-12-22.

| From | What to take | Write it from | Our size | Licence; state |
|---|---|---|---|---|
| MLIR | A verifier per level, passes with no hidden state, locations, mixed levels | [Paper][mlir] | 800–1,500 with text form | Apache-2.0 with LLVM exceptions; C++, 23.1.8, 2026-12-15 |
| xDSL | MLIR's ideas in Python **[unverified]**; I read only its licence and release | MLIR paper | as above | Apache-2.0 with LLVM exceptions; Python, 0.80.0, 2026-12-18 |
| CIRCT, FIRRTL | Rules for which names survive; annotations on named targets | [Spec][firrtl], [rationale][circt] | 200 | CIRCT: Apache-2.0 with LLVM exceptions, C++, 1.166.1, 2026-12-18. Spec: no licence found, 6.0.0, 2026-05-12 |
| LLHD | Levels as subsets | [Paper][llhd] | idea | Apache-2.0 and MIT files; Rust, last push 2022-04-20 |
| Calyx | Two linked descriptions | [Paper][calyx] | idea | MIT; Rust, 0.7.1, 2024-02-29 |
| rustc, Salsa | Recorded reads, hashes, early stop | [Guide][rustc], [book][salsa] | 300–500 | Salsa: Apache-2.0 and MIT files; Rust, 0.29.0, 2026-12-16 |
| LEF, DEF | Status on objects; outside view of a block | Manuals: [LEF][lef], [DEF][def] | 200–300 | Manual's terms not read; 5.8, 2022-09 |
| OpenROAD | Nets keep their routes while others are routed | [Documentation][grt] | 300 | BSD-3-Clause; C++, pushed 2026-12-23 UTC |
| ECO-system | Keep good decisions, redo bad regions, widen when needed | [Paper][roy] | 400–700 | Code not looked at; 2007 |
| Bump and refit | Shift neighbours, topology held | [Paper][verma] | 600–1,000 | Code not looked at; 2001 |
| LLVM | Shrinking a failing input | [Chapter][aosa] | 150 | Apache-2.0 with LLVM exceptions |

**Build on MLIR, CIRCT or xDSL? No.** They are made for operations that pass values to each
other. A board is a graph in a plane: gaps, orders and regions. I found nothing in them for that,
for testing a gap or for keeping old copper, and that is the hard part **[inference]**. Typed
Python data with a verifier, a text form, names and locations takes most of the good. Skip
dialects, a rewrite engine and generic operations until two real passes need them.

No other library is needed. Start with requirements 1, 6 and 7. Recording what was read can
wait: at 100 parts it is for keeping copper, not for speed.

### For me to decide

Neither changes the choices above.

- The FIRRTL specification's repository states no licence that I could find.
- Two patents came up: [US 10,606,976][p1] on routing for ECOs (IBM), and
  [US 7,134,112][p2] on incremental routing (Xilinx), with an inventor named as in bump and refit.
  Google Patents lists both as expired, and says its status is not a legal conclusion. I made
  no patent search.

## Still open

- Whether a least-movement solver can hold topology and also stay tidy after many changes.
- Whether pours have a topology that can be kept. Digital chips give no model.
- Which limits designers will accept. Nothing here says what they are for boards.

## What I could not get

- The full HOPL paper on Verilog (403); I read its abstract. Sangiovanni-Vincentelli's "The
  Tides of EDA", and the 1979 Bristle Blocks paper in full.
- Hitchcock's 1982 static timing paper, Cadence's history of timing sign-off (403), the
  SDC and Liberty manuals, and OpenAccess's documentation.
- The FIRRTL paper of 2017. The specification stands in for it.
- Any primary account of how the silicon compiler companies ended.
- I read Conway, Johannsen and Seiler in Internet Archive copies; their own sites did not
  answer a fetch.

[conway]: https://web.archive.org/web/20210105135711/http://ai.eecs.umich.edu/people/conway/Memoirs/VLSI/Lynn_Conway_VLSI_Reminiscences.pdf
[intel]: https://kolodny.net.technion.ac.il/files/2016/07/IntelCADPaperFinal2.pdf
[joh]: https://thesis.library.caltech.edu/4476/3/johannsen_dl_1981.pdf
[hopl]: https://hopl4.sigplan.org/details/hopl-4-papers/6/Verilog-HDL-and-its-ancestors-and-descendants
[shmj]: https://www.shmj.or.jp/english/pdf/ic/exhibi730E.pdf
[seiler]: https://thesis.library.caltech.edu/10769/1/Seiler_1980_Mastersthesis.pdf
[wiki]: https://en.wikipedia.org/wiki/Silicon_compiler
[zhu]: https://www.eecg.utoronto.ca/~jzhu/silicon_web/index.html
[lef]: https://wyz569.github.io/virtuoso/doc/lefdefref/LEFSyntax.html
[def]: https://wyz569.github.io/virtuoso/doc/lefdefref/DEFSyntax.html
[sky]: https://github.com/google/skywater-pdk/blob/main/docs/contents/file_types.rst
[sta]: https://github.com/The-OpenROAD-Project/OpenSTA/blob/master/README.md
[grt]: https://github.com/The-OpenROAD-Project/OpenROAD/blob/master/openroad/grt/README.md
[odb]: https://woset-workshop.github.io/PDFs/2019/a6.pdf
[coudert]: https://web.eecs.utk.edu/~dbouldin/courses/551/timing-closure.pdf
[boese]: https://vlsicad.ucsd.edu/Publications/Conferences/124/c124.pdf
[ren]: https://past.date-conference.com/date16/files/proceedings/2013/pdffiles/08.3_2.PDF
[roy]: https://web.eecs.umich.edu/~imarkov/pubs/jour/tcad07-eco.pdf
[verma]: https://cecs.uci.edu/~papers/compendium94-03/papers/2001/iccad01/pdffiles/03c_3.pdf
[inc]: https://cecs.uci.edu/~papers/compendium94-03/papers/2000/iccad00/pdffiles/05a_1.pdf
[aosa]: https://aosabook.org/en/v1/llvm.html
[mlir]: https://arxiv.org/pdf/2002.11054
[llhd]: https://arxiv.org/pdf/2004.03494
[calyx]: https://arxiv.org/pdf/2102.09713
[firrtl]: https://github.com/chipsalliance/firrtl-spec/blob/main/spec.md
[circt]: https://github.com/llvm/circt/blob/main/docs/Dialects/FIRRTL/RationaleFIRRTL.md
[rustc]: https://github.com/rust-lang/rustc-dev-guide/blob/main/src/queries/incremental-compilation-in-detail.md
[salsa]: https://github.com/salsa-rs/salsa/blob/master/book/src/reference/algorithm.md
[ti]: https://ti.com/lit/pdf/SLYT512
[p1]: https://patents.google.com/patent/US10606976B2/en
[p2]: https://patents.google.com/patent/US7134112B1/en
