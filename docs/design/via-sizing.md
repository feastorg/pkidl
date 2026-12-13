# A via on a path, sized and measured

Proposed 2026-12-13 for #104. 1 and 2 are built; 3 and 4 wait for a board that needs
them.

## The problem

Every class has the one via, 0.8 mm across with a 0.4 mm hole (`pkidl.project.NetClass`).
A `path(..., current=)` makes its tracks as wide as the current needs, and a via on the
same path is whatever that one via is. A reading counted a via as no resistance. The neck
(#126) goes round a via's barrel at pi times its hole, which is the barrel's
circumference: it does not say how much copper the barrel has.

## What the sources say

- **IPC-2152 (2009), as quoted by Brooks and Adam:** "The cross-sectional area of a via
  should have at least the same cross-sectional area as the conductor", and where it has
  less, several vias can make up the difference. IPC-2152 itself was not read: it is not
  free. Brooks and Adam quote it in [PCD&F, 2015][pcdf] and give it as page 26 in
  [EDN, 2021][edn].
- **Brooks and Adam measured it by simulation and found the rule conservative.** On
  1.6 mm FR4 with a 0.26 mm via plated 0.03 mm and 1 oz traces ([EDN, 2021][edn],
  Table 1):

  | Trace | Trace area | Current | Hottest trace | Hottest via |
  |---|---|---|---|---|
  | 0.5 mm | 0.017 mm² | 3.0 A | 68.0 °C | 64.6 °C |
  | 0.64 mm | 0.0218 mm² | 3.5 A | 69.5 °C | 67.7 °C |
  | 1.3 mm | 0.0442 mm² | 5.0 A | 62.9 °C | 66.7 °C |
  | 2.5 mm | 0.0850 mm² | 6.5 A | 52.3 °C | 60.2 °C |
  | 5.0 mm | 0.1700 mm² | 9.0 A | 47.3 °C | 59.6 °C |

  The via's area is about 0.0218 mm². Where it is at least the trace's (the first two
  rows) the via ran cooler than the trace. Where the trace had two to eight times its
  area, the via ran 4 to 12 °C hotter than the trace, not hundreds of degrees as a track
  of its area would. Their words: the via's temperature is "determined by the temperature
  of the parent trace", not by its own current. They are the authors of the fit pkidl
  sizes tracks by (`pkidl.paths.needed`).
- **The barrel's area.** KiCad's via calculator takes it as π · (d + t) · t, with d the
  finished hole and t the plating
  (`pcb_calculator/calculator_panels/panel_via_size.cpp`, `OnViaCalculate`, master, read
  2026-12-13). A KiCad via's drill is its finished hole.
- **The plating.** A search found IPC-6012's minimum average hole-wall copper given as
  20 µm for Class 2 and 25 µm for Class 3, and 18 µm and 20 µm at the thinnest point,
  only in fabricators' blogs, which were not read in full. IPC-6012 itself was not read:
  it is not free. KiCad's calculator defaults
  to 35 µm, which no fabricator promises.

## What that comes to

Area at 20 µm against what a 1 oz track needs (`needed`, rounded):

| Path | Track | Track area | Hole needed at 20 µm |
|---|---|---|---|
| 1.5 A at 20 °C | 0.308 mm | 0.0108 mm² | 0.2 mm |
| 1.5 A at 10 °C | 0.562 mm | 0.0197 mm² | 0.3 mm |
| 2 A at 20 °C | 0.507 mm | 0.0177 mm² | 0.3 mm |
| 2 A at 10 °C | 0.926 mm | 0.0324 mm² | 0.5 mm |
| 3 A at 10 °C | 1.874 mm | 0.0656 mm² | 1.05 mm |
| 5 A at 10 °C | 4.556 mm | 0.1595 mm² | 2.55 mm |

The 0.4 mm hole has 0.0264 mm² at 20 µm, so it covers a 1 oz track up to 0.754 mm wide.

On the corpus as the Corpus workflow built it (run 49133897872), every via on a path's net
is the 0.8 mm via with its 0.4 mm hole. That is 4 on BB-PWR-8009's GND (1.5 A), 3 on the
Mk2's VIN and 1 on its GND (2 A at 20 °C), and 1 on the bench supply. **None is short of
its track by the rule.** Whether each is on the way between a path's ends or on a branch
was not looked at.

One via does not scale. At 3 A and 10 °C a single via needs a 1.05 mm hole, and at 5 A
a 2.55 mm one. The rule's own answer is several vias, which the router does not
lay: it puts one via wherever a track changes layer.

## Proposal

1. **Measure first.** A reading counts each via on the way between a stretch's ends as a
   resistance, ρ · L / (π · (d + t) · t), with L the board's thickness from the board file
   (`general (thickness)`). It says where a via's barrel has less area than the path's
   track needs, as it says a narrow track: `a via of 0.4 mm at (x, y) has 0.0264 mm²,
   where 2 A needs 0.0324 mm²`. Nothing is changed for it.
2. **The plating is a rule.** `rules(plating=)`, 20 µm where nothing says, IPC-6012
   Class 2's average as fabricators give it. A board for Class 3 says 25 µm.
3. **Size the via of a wider class only when the one via falls short.** The class's via
   is then the smallest hole in 0.05 mm steps whose barrel has the track's area, with the
   ring the one via has, 0.2 mm. A board whose paths the one via covers is the same bytes.
   Under path-first the path's vias are in its group, and the rules file holds them to the
   hole with `hole_size` as it holds the tracks to the width.
4. **Past a hole of 0.6 mm, nothing is sized:** the reading says so and the board file
   says what to do (a pour, a wider rise, or a path on one layer). How large a hole is
   allowed is the open choice below.

## What it does not do

- Lay several vias side by side, or a via array, for one path.
- Keep a path on one layer.
- Count a via's own warming: the rule and Brooks and Adam's figures are of a via in a
  track; a via in a pour is cooler still, and nothing measures that.
- Blind, buried or micro vias.

## To decide

1. **Build 1 alone, or 1 to 4.** Measuring needs no router change and no new statement
   beyond `plating=`, and no corpus board today has a via short of its track. Sizing
   changes the router's job and the rules file for boards none of the corpus needs yet.
   Recommended: 1 and 2 now, 3 and 4 when a board needs them.
2. **The plating where nothing says.** Recommended: 20 µm. The other is 25 µm (Class 3),
   or 35 µm, KiCad's default, which over-states every via.
3. **The largest hole sized (if 3 is built).** Recommended: 0.6 mm, which covers 2.2 A
   at 10 °C on 1 oz (the 0.4 mm hole covers 1.77 A).

[pcdf]: https://pcdandf.com/pcdesign/index.php/editorial/menu-features/10338-thermal-management-1510
[edn]: https://www.edn.com/myths-and-reality-about-via-size-and-temperature/
