# Prior-art survey: how board-as-code tools are built inside

Surveyed 2026-12-22 for `docs/design/compiler.md`. It builds on [`pcb-tools.md`](pcb-tools.md)
and does not repeat it. Links are to what I opened; **[unverified]** marks the rest.

## The short answer

**JITX already has the level pkidl calls new.** Every route in it, even a hand-drawn one, is
held as a topology, and the copper is computed from it. When parts move, the old topology is
walked again on the new board. It ships. It is closed.

What JITX does not document is that level as something to write out, compare, carry to another
board or check by itself. That is what is left for pkidl, with pours, vias and currents.

## Where each tool has a level

| Tool | Before layout | Between netlist and coordinates | Coordinates |
|---|---|---|---|
| JITX | Python object tree | **Yes: topological routes**, inside the runtime | Computed from the routes |
| tscircuit | `source_*` elements | Only inside the router, then thrown away | `pcb_*` elements |
| atopile | Typed graph and solved parameters | No | A KiCad file, by hand |
| Diode `pcb` | Typed netlist with module paths | No | A KiCad file, by hand |
| Polymorphic Blocks | Block graph with constraints | No | Not its work |
| CuFlow | None | Partly: a bundle keeps its order | Python objects |
| Horizon, LibrePCB, KiCad | Netlist | No | The board file |

## Tool by tool

### JITX (closed)

Read: its [router](https://docs.jitx.com/en/latest/essentials/physical_design/autorouter.html),
[pours](https://docs.jitx.com/en/latest/essentials/physical_design/pours.html),
[kinematic tree](https://docs.jitx.com/en/latest/essentials/physical_design/kinematic-tree.html),
[layout constraints](https://docs.jitx.com/en/latest/essentials/physical_design/layout-constraints.html) and
[route API](https://docs.jitx.com/en/latest/api/jitx.circuit.html).

- **The level.** A route is one leg, on one layer, between two pads, vias or control points. It
  is its two ends and the way it goes round each obstacle: a homotopy class. Width, clearance
  and pad shape are not in it. One stored form is a rubber band: the obstacles it
  turns at, and on which side of each.
- **The steps.** Find the legal connections. Search for topological routes that fit. Compute
  the least copper that follows them. JITX says the first and last are deterministic, and that
  the middle one is NP-hard.
- **Failure.** A route that passed the search can still fail as geometry. It then stays as a
  rubber band and is tried again when anything changes.
- **When something moves.** Its route is shifted, walked again among the obstacles as they are
  now, and checked. What fails is routed again from nothing. JITX promises the same routes only
  where the ends and the obstacles all moved together and there is still room. Everything else
  is "best effort only".
- **In source.** A route in Python has two ends, a layer and an optional sketch: a list of
  points for the router to follow. So the source says a topology by example, in coordinates. It
  does not say "between R4 and R5".
- **Pours are outside it.** The router does not consider pours, and a track may cut one in
  pieces. A "dynamic" pour is better: the region nearer to a chosen track than to any other.
- **Vias are outside it.** They are placed objects that legs end on.
- **Reuse.** A circuit's code placements and routes come with each instance, in its own frame.
  I found nothing on carrying a routed block to another stackup.
- **Hand edits** live in a layout file
  [beside the project](https://docs.jitx.com/en/latest/getting-started/project-basics.html),
  and [do not change the source](https://docs.jitx.com/en/latest/app-notes/interactive-design-session.html).
- **Electrical.** Rules match tags by priority. Signal constraints are
  [timing, skew and loss](https://docs.jitx.com/en/latest/essentials/SI/constraints.html). No
  current, voltage drop or return path.

**History.** [JITPCB](https://davidbiancolin.github.io/papers/JITPCB.pdf) at Berkeley had
hierarchical layout functions in Stanza, and EAGLE routed. DARPA funded Berkeley, Northrop
Grumman and JITX for a no-human layout generator [unverified: search summary of IEEE Spectrum].
ESIR was called an open standard for component data [unverified]. Its
`open-components-database` repository now returns "Not Found". JITX
[left Stanza for Python](https://blog.jitx.com/jitx-corporate-blog/whats-new-in-jitx-2025)
because of Python's libraries, because AI models write it well, and because customers asked.
The same post claims 8 traces where a customer's package tool fitted 6 or 7: JITX's figure.

### tscircuit (open)

Read: [circuit-json](https://github.com/tscircuit/circuit-json) `src/source`, `src/pcb`;
[tscircuit-autorouter](https://github.com/tscircuit/tscircuit-autorouter) `lib/types`,
`lib/solvers`, pipeline 7; [core](https://github.com/tscircuit/core)
`lib/components/primitive-components/Group`, `docs/`.

- **IR.** Circuit JSON is a flat list of typed elements: `source_*` for the circuit, `pcb_*`
  for geometry. A trace is a list of points. Errors and measured results are elements too.
- **A hidden level.** The router divides the board into regions, gives each a capacity, chooses
  which regions each connection crosses, puts crossing points on their shared sides, and only
  then draws inside each region. Its
  [own article](https://github.com/tscircuit/tscircuit-autorouter/tree/main/docs/blog-post)
  calls it topological. The regions are rectangles with coordinates, made from one placement.
  The plan is not an element of Circuit JSON.
- **Small changes.** The board is routed again. A cache helps only where the router's whole
  input is identical.
- **Reuse.** Fixed copper can be
  [saved in a block's own frame](https://github.com/tscircuit/core/blob/main/docs/saved-fanout-trace-paths.md)
  and is moved and turned with it. If a pin is not where the path starts, it is an error and
  not a stretch.
- **Electrical.** Net voltages, a capacitor-charging current, bus skew, length, spacing and
  impedance results. No path current. A
  [return-current experiment](https://github.com/tscircuit/core/blob/main/docs/pcb-return-current-simulation.md)
  can be declared, but core does not solve it.
- **State.** 3,230 stars, pushed 2026-12-22.

### Diode's Zener and `pcb` (open)

Not in `pcb-tools.md`. Read: [diodeinc/pcb](https://github.com/diodeinc/pcb)
`crates/pcb-layout`, `crates/pcb-ir/src/lib.rs`, `docs/pages/spec.mdx`.

- **Two IRs, neither for layout decisions.** The netlist is typed. `pcb-ir` has real levels in
  the MLIR style, but starts at finished fabrication data and goes down to artwork and drill.
- **The best answer to small changes among tools that keep hand layout.** Its
  [layout sync](https://github.com/diodeinc/pcb/blob/main/crates/pcb-layout/README.md) divides
  the KiCad file in two. The netlist owns which parts exist and their nets. The designer owns
  placement and copper. A sync is a plan of operations made by a pure function. A board in sync
  gives an empty plan and is not written. Renames are declared, so a renamed module keeps its
  layout.
- **Reuse is a copy, once.** A new module instance takes the module's own KiCad layout, moved as
  a rigid block. After that the two are separate.
- **Electrical.** Values with units and bounds; voltage ranges are checked where a net enters a
  module. Impedance becomes a KiCad net class. I found no current on nets.
- **State.** 557 stars, 0.4.119 on 2026-12-18.

### atopile and faebryk (open)

Read: [atopile](https://github.com/atopile/atopile) `src/atopile/compiler/README.md`,
`src/faebryk/core/solver/README.md`, `src/faebryk/exporters/pcb/layout/layout_sync.py`.

- A real front end: a parser, a type graph, a linker, then a design graph. Parameters are sets,
  and a solver narrows them until a part can be picked. A power rail has a maximum current.
- The compiler stops at the netlist. Layout is a KiCad file, so nothing solved about current
  reaches copper. Reuse is copied geometry, and cannot be turned.
- **State.** Slowing in the open. `main` last changed on 2026-03-11. The October push was to a
  branch about the README. I found no stated reason.

### Polymorphic Blocks / EDG (open)

Read: [PolymorphicBlocks](https://github.com/BerkeleyHCI/PolymorphicBlocks)
`proto/edgir/elem.proto`, `edg/electronics_interfaces/VoltagePorts.py`,
`edg/electronics_model/SvgPcb*.py`; the [UIST 2020 paper](https://lab11.eecs.berkeley.edu/content/pubs/lin20polymorphic.pdf).

- **The best electrical typing here.** Ports have types. A connection is an object with its own
  rules. On a supply it adds up what the sinks draw, as ranges, and checks that against the
  source. Blocks can be abstract and refined later.
- The paper says it does not address layout. An experimental SVG-PCB export has layout
  templates for a few blocks.
- Its [layout guide](https://github.com/BerkeleyHCI/PolymorphicBlocks/blob/master/getting_started_hierarchy_layout.md)
  reuses blocks through a KiCad plugin that copies, and warns that a different footprint needs
  fixing by hand.
- **State.** 95 stars, release 0.5.2 on 2026-08-17. Its examples page lists many built
  boards.

### Layout as a program: CuFlow, SVG-PCB, BHDL, PCBmodE

- [CuFlow](https://github.com/jamesbowman/cuflow): the "river" is
  [a bundle of tracks at fixed spacing](https://excamera.substack.com/p/the-geometry-of-river-routinghtml)
  that goes forward and turns as one. Order is kept, and spacing holds by construction. Still
  used by its author; 310 stars.
- [BHDL](https://forrestbao.github.io/publications/BHDL_DAC_2021.pdf): blocks are stacked,
  turned and aligned by combinators, with an autoplacer for the rest. No routing.
- [SVG-PCB](https://cba.mit.edu/docs/papers/22.11.SVG-PCB.pdf): code and drawing edit each
  other. A wire is a list of points, which may be a pad's position.
- [PCBmodE](https://github.com/boldport/pcbmode): JSON to Inkscape and back, Python 2.7. Last
  commit on the default branch 2019-12-23.

In all four the program is the layout. Change a package and its arithmetic has to be right
again.

### SKiDL, KiCad, Horizon, LibrePCB

- [SKiDL](https://github.com/devbisme/skidl) 3.1.0 (2026-12-20) still ends at a netlist, a
  schematic or a starting board file.
- [KiCad 10](https://docs.kicad.org/10.0/en/pcbnew/pcbnew.html) Repeat Layout matches two
  channels by graph isomorphism, not by name, and explains a mismatch. Then it copies geometry,
  only on layers that both areas have. Design blocks copy too. The IPC API is in
  `pcb-tools.md`.
- [Horizon](https://github.com/horizon-eda/horizon) (`src/board/track.hpp`) and
  [LibrePCB](https://github.com/LibrePCB/LibrePCB) (`bi_netline.h`) tie a track's end to a pad or
  junction by identity, not by a matching coordinate. KiCad's file does not.

### Altium, Cadence, Siemens

- [Altium reuse blocks](https://www.altium.com/documentation/altium-designer/schematic/design-reuse/reuse-blocks)
  hold a schematic and one or more finished PCB layouts, to choose from.
  The page is silent on differing stackups.
- Allegro modules match layers by name on import [unverified: forum]. Its constraint sets carry
  a net's branching order and are applied to nets that match [unverified]. Allegro's flow
  planning and Xpedition's sketch plans let a person draw a rough path that a router fills
  [unverified: their public pages gave no detail].

I could not establish whether any of those plans is saved, checked or moved between boards.

### New in 2026

- [pcb-ir](https://github.com/awanga/pcb-ir): "LLVM for PCBs". Its schemas hold geometry,
  connectivity and stackup. An intent layer is planned. No topology. 0 stars, last push
  2026-09-29.
- [AutoPCBLayout](https://github.com/horizon428/AutoPCBLayout): "physical PCB compiler". One
  board structure with coordinates, plus an intent record with rail current and allowed drop;
  its scoring compares a solved drop with that limit for the largest rail. It reports 92.2 per
  cent routed and 28 rule errors on its own example. Created 2026-12-04, last
  pushed the next day, 1 star.

## Across the tools

1. **Reuse** is nearly always copied geometry. JITX computes copper for each instance. Nobody
   documents a routed block going to another layer count or manufacturer.
2. **A small change:** JITX repairs; Diode keeps all and leaves the gaps to a person; tscircuit
   starts again; atopile leaves it to KiCad.
3. **Electrical types:** Polymorphic Blocks and atopile have current on supplies and stop before
   layout. JITX has layout and no current. No mature tool joins them.
4. **Abandonment:** PCBmodE by silence, ESIR's repository gone, atopile's open branch quiet.
   JITX is the only one that says why it dropped something: its private language.

## What nobody has done

Not found in anything above:

- A topology in a documented file, named by the parts it passes, that a person can diff.
- The same topology used on two boards, or under two manufacturers' rules, with a check that it
  still is the same.
- A topology that includes pours, return paths and vias.
- A stated current carried from the circuit, through the plan, to the narrowest copper.
- A guarantee for each level. JITX's own text says its levels can disagree.

**So the gap is not "a topology level". It is a topology level that is open, durable, portable
and covers power.** The claim should be made in those words.

## What can be reused

Ideas and formats to learn from and write again, on numpy and shapely. Sizes are my guesses, in
lines of Python. Licences are from each project's licence file.

| What to take | Rewrite from | Our size | Licence, state |
|---|---|---|---|
| **Rubber-band route**: ends plus obstacles turned at, with a side. Unique for each topology | JITX router page | 600–1,000 with the geometry | Closed; docs of 2026-12-08, release 4.8 |
| **Re-walking** an old route on a changed board, and keeping one that does not fit | Same page | 200–300 | Same |
| **Pour as the region nearest a track** | JITX pours page | 150 with shapely's Voronoi | Same |
| **Capacity before geometry**: regions, room on shared sides | tscircuit's router article | 500–800 | MIT; December 2026, TypeScript |
| **Bundles** that keep order and turn as one | CuFlow article | 150 | BSD-3; December 2026, Python |
| **Ownership split and empty plan** | `pcb-layout` README | 400 | MIT; December 2026, Rust |
| **Paths and declared renames** as identity | Same README, `spec.mdx` | 150 | Same |
| **Connections as objects** that sum current as ranges | UIST 2020 paper | 400 | BSD-3; December 2026, Python and Scala |
| **Block matching by graph isomorphism**, with reasons | KiCad manual | 200 | Manual: GPL-3.0+ or CC-BY 3.0+; KiCad 10 |
| **Results as elements**: rule, wanted, measured | Circuit JSON README and docs | 100 | ISC; December 2026, TypeScript |
| **Track ends tied to pads by identity** | Common to Horizon and LibrePCB | 50 | GPL-3.0 both; Horizon 2.7.2, LibrePCB 2.1.1 |
| **Combinators** for stacking and aligning | BHDL paper | 100 | Paper; code not read |

No other library is worth adding.

### Parts and blocks

| Library | What it has | Licence |
|---|---|---|
| [KiCad libraries](https://www.kicad.org/libraries/license/) | Footprints and symbols; what pkidl reads now | CC-BY-SA 4.0, with an exception for designs |
| Zener `lib/std` | Generic passives, typed nets and interfaces, a KiCad footprint subset | MIT; the footprints carry their own licence file |
| `edg/parts`, `edg/circuits` | Parts with voltage and current limits as data; about a dozen routed KiCad blocks in `examples/prerouted_blocks` | BSD-3 |
| atopile library | About 100 modules and interfaces | MIT |

Take EDG's data model: limits belong to pins. KiCad footprints stay the source of packages. No
block library here holds layout that adapts.

### Where src/pkidl does it worse

- **`copper.py` (839 lines) keeps a track by where it was.** A pad that moves loses the track that
  ended on it. A rubber band moves with it. Redo this first.
- **`layout.py` stores tracks as points**, with no tie to the pads they serve. Horizon and
  LibrePCB do better.
- **`circuit.py` identifies a part by its reference.** Renumbering loses the layout. Module
  paths with declared renames do not.
- **Currents are typed by hand** in each `path()`. EDG gets a supply's total from its parts.
- **Blocks are functions that return statements.** They have no ports, needs or checks.
- **`fill.py` (847 lines) models KiCad's fill** so an external router can see planes. A planner
  that owns pours needs far less of it.

`neck.py` is the exception. I found no tool that measures the least cut of copper against a
stated current. Keep it.

### For me to decide

- Every licence above is recorded and none changed the ranking. The design I rank first is
  described only in a closed product's public documentation.
- Patents seen: Cadence's [US6928633](https://patents.google.com/patent/US6928633B1/en), an IC
  layout with topological routes, filed 2002; Google lists it as expired, adjusted date
  2022-11-20. US7089524, on vias without a coordinate, is from the same search [unverified,
  status not read]. Two searches found no JITX patent; I did not search a patent register.

## An interchange form

**None of these can be pkidl's IR.** Circuit JSON is the nearest: open, typed, broad. But it has
no topology, and its coordinates are absolute. pcb-ir is unproven. IPC-2581 and ODB++ describe a
finished board [unverified: not opened]. KiCad's file stays the output.

pkidl should write its own small format for levels 2 and 3, and borrow Circuit JSON's shape:
flat typed records with stable identities, and results beside them.

## What this contradicts in compiler.md

1. **"Can the copper be made again from its topology alone?" is mostly answered.** For tracks,
   JITX ships it. The experiment should test what is not known: pours, vias placed by the
   compiler, topology stored without the old coordinates, and no fallback search.
2. **Level 3 is too weak if it only forbids crossings.** JITX checks width and clearance while
   it searches; tscircuit budgets capacity first. "Every gap has room" belongs partly to step
   2 to 3, or most plans will die in step 3 to 4.
3. **A topology is not still true because a part moved a little.** Obstacles define the space
   it lives in. When they change order, the route has to be read again. Level 3 needs a rule
   for when it stays valid.
4. **"Between R4 and R5" needs a naming rule.** Add R6 in that gap and the name is stale.
   Working tools use obstacles and sides, not gap names.
5. **"Stops and says why" loses work.** JITX keeps the route that failed and finishes the rest.
   Failure should be per route, kept in level 3.
6. **A block cannot carry one level 3 everywhere.** Level 3 names layers, so two layers and four
   are different topologies. A block needs level 2, its needs, and a topology per stackup, or a
   new search. Step 5 should say which.
7. **Nobody owns a hand edit.** The levels do not say what happens when someone moves a track in
   KiCad. Diode's split is the best answer I found.
8. **"Topology" is a crowded word.** KiCad means the circuit's graph by it. JITX renamed its
   signal `Topology` to `SignalPath` in [4.8](https://docs.jitx.com/en/latest/release-notes.html).
   "Route plan" would be clearer.

## What I could not get

- JITX: its runtime, layout file format and any paper on its router. No account, no trial.
- ESIR's specification, and `open-components-database`. The JITX standard library's old
  repository is gone too.
- Cadence's forum refused the fetch (403). Its constraint guide and Siemens' sketch page had
  no detail.
- I ran none of the code. Quality claims are the projects' own.
- Search was one pass. "Not found" means in the sources linked here.
