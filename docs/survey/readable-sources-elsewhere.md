# Where a readable source replaced hand work, and where it did not

Surveyed 2026-12-26 for `docs/design/is-it-possible.md`. A linked claim is from a source I opened. **[unverified]** is
recalled, or seen only in a search result. **[inference]** is my own step. Chips are in `hdl-and-compiler-lessons.md`.

## The answer

- A source won where the content means something without its place (cloud set-ups, notes, running text), or where one
  description is made again many times (parametric parts, a national map).
- For shapes, the source that won was **recorded while drawing, not typed**.
- No field I looked at got rid of the last corrections and kept the old standard. They gave up some of the standard,
  or kept the corrections in a place of their own, or went back to the drawing.
- Boards meet none of my eight conditions fully, and fail four, two of those only mostly.

## Field by field

### Mechanical CAD

**With a history of features.** Pro/ENGINEER's stated aim was that the cost of a design change "ought to be as close
to zero as possible" ([Weisberg][weis]). The user draws and the program keeps the recipe; it is now the normal way
**[unverified]**. The cost is there too: in extreme cases "the user was forced to totally recreate the model"
([Weisberg][weis]). A survey of more than 150 firms (Aberdeen, as quoted by [Davis][davis]) found designers "often end
up spending more time fixing models than if they had simply started from scratch".

**As code.** I found no share of users. In [interviews with 20 OpenSCAD users][oscad], 15 found it hard to place one
part against another. Three prized it for version control.

**One source, many parts.** The best numbers are from [Thingiverse][thing], over 175,000 designs up to 2014: 1,692
parametric designs, fewer than 1%, had made 74,949 others, 42% of the site. But the popular ones mostly added text or
pictures, and only 59 of the things made were ever built on again.

A reference to an edge can be lost when a parameter changes; one [code framework][topo] avoids it by naming its
reference geometry.

### TeX and page layout

About 26% of submissions to 54 journals in 15 fields were in LaTeX, with large differences between fields (Brischoux
and Legagneux, as cited by [Knauff and Nejasmic][knauff]).

They gave 40 people 30 minutes to retype set texts. Word users wrote more, with fewer formatting errors, in prose and
tables; LaTeX users did so on equations (13.7 errors against 21.9). A [critic][djb] points out that revision, where
the gain is claimed, was never timed.

The last corrections have been counted. With standard LaTeX, [Mittelbach][mit] found **4 to 16% of columns** in his
test books would need attention by hand. "The source gets cluttered with formatting instructions" that suit no other
format ([talk][mittalk]). His better algorithm needs almost none, once it may set paragraphs a line longer or shorter.

### User interfaces

Here the text won. Flexbox laid out 74% of mobile pages in 2022, up from 49% in 2019 ([Web Almanac][css]). Screens
come in many sizes, so one drawing cannot be right **[inference]**.

Apple has both. A developer on its [forum][apple] gives the case against drawn storyboards: "two sources of truth",
hard to review, merge conflicts. It is one thread.

In a [survey of 114 designers][uxr], 86% of 87 wanted the code to match the drawing closely. 57% sometimes met a
difference and 26% almost always. Of those who answered, 59% then had to change the *design* to come nearer the code.
**Where two descriptions exist, the one that ships wins.**

With 12 students, [constraints][z12] were quicker and more exact than a grid for changing a complex layout, and slower
for a first one. With 16 people, a [builder that writes the constraints as one drags][z13] beat a mainstream grid
builder on every task.

**Against this:** many sites are made in visual builders. Wix and Squarespace alone were 4.3% of mobile sites in 2024
([Web Almanac][cms]). There the text is only output **[inference]**.

### Infrastructure as code

The strongest win, and the best record of drift, though from one vendor that sells the cure. In 2025, 89% of
"hundreds" of respondents used it and **6% had everything in it** ([Firefly][ff25]). In 2026, **48% changed production
outside the source several times a week**, and 35% tied drift to several costly incidents ([Firefly][ff26]; I found no
sample size).

[Interviews at one cloud provider][nsync] give the reasons: emergencies, tuning and debugging, where a click is
quicker. The next run then overwrites the change.

The tools can show the difference first, [accept it into the record][tfd], or [ignore named things][tfi]: a lock,
written in the source.

### Diagrams

Most text formats "only support automatic layout" ([Structurizr][struct], a vendor that sells both). Its own tool
keeps the model in text and the layout is dragged. Graphviz can [pin][pin] a node, in two of its engines.

In Green and Petre's tests of electronics designers used to LabView, comparing two texts was fastest and two pictures
slowest (from [slides][petre] about the paper).

### Music

The nearest likeness: symbols placed by rules and judged by eye. LilyPond's authors say "people cannot be replaced
completely" ([essay][lily]).

**I counted the corrections**, in the 2,130 folders of LilyPond source in the [Mutopia][mutopia] archive, with
comments and headers removed. A folder is about one piece.

| In the source | Folders | Median, where there are any |
|---|---|---|
| Any override of how a thing is drawn, style included | 74% | 6 |
| A thing moved or bent by numbers (`extra-offset`, beam positions, curve points) | **31%** | 4 |
| A forced line or page break | 28% | 3 |

So two in three have no move by number. But volunteers may let faults stand, and a text search is rough.

Publishers had not followed by 2014. A survey of European houses named Score, Finale and Sibelius only, as told in a
[list post][ue]. On the [same list][tweak], two who engrave with it agree that no tweaks at all is impossible. Their
practice is the useful part: **keep the notes clean, and the corrections for one printed edition in a separate file**.
A [library][engraver] does it, addressing each correction by bar and beat.

### PLCs: ladder and structured text

Here the drawing holds. Ladder is "first choice" (87% of users in 2009 **[unverified]**), with structured text gaining
([Control Design][cd], 2025, quoting suppliers and integrators). It looks like the circuit. In a [survey of 175
engineers][fizz], 69% got at least one of ten simple ladder questions wrong. Text was not tested.

### Knitting and sewing

For knitting machines, a [compiler][knit] turns tubes and sheets into needle instructions. On its teapot "several
dropped stitches were manually corrected". In industry the designer describes and a technician programs, and what is
meant is often misread (Eckert, as reported in a [later study][munk]).

[FreeSewing][fs] draws dozens of designs in code to anybody's measurements. [GarmentCode][garment] was tried on one
commercial pattern. It gave the shape, and could not say folds, double layers or inner darts.

### Maps

**The clearest case of hand placement replaced.** Dutch cartographers made the 1:50,000 map from the 1:10,000 one by
hand. It was meant to take two years, and took five or six. By 2014 the agency reported the whole country in three
weeks, with no hand correction allowed ([Stoter and others][kad]). What decided it:

- They **did not try to copy the old map**, and changed its specification where that gave a better result.
- They asked users, who preferred a good map now to a perfect one years later.
- It took over 200 sub-models, each for one situation.
- They make everything again each time, because keeping links to the old map "proved to be very difficult".

These are the agency's own people. A [map developer][osm] called it "largely marketing hyperbole" in 2018, and said
the 1:50,000 map then on offer was still the old style. Place names were a hard part of the [pilot][kad11].

### Buildings

In a UK survey 73% said they use BIM in 2020, but 23% of those on every project ([summary][nbs]). The model is drawn.
Hong Kong's [rules for submitting plans][bd] show where it stops: typed-in dimensions "are not acceptable", yet it is
"common practice to use 2D details created by CAD, to complement the BIM model".

Of [572 Belgian architects][belg], 12.5% used parametric tools regularly. [Davis][davis] measured 2,002 shared
Grasshopper models by 575 designers: 48% had no grouping, name or explanation of any kind. **A source is not readable
because it is a source.**

## The last ten per cent

| Way | Who | What it costs |
|---|---|---|
| Lower or change the standard, allow no hand work | Dutch map, CSS | The old look. Needs users who agree |
| Corrections inside the source | TeX, most LilyPond | Clutter; wrong at the next format |
| Corrections beside the source, by name | LilyPond library, Structurizr, `ignore_changes` | They can go stale, and need names that last |
| Finish in another tool | BIM details, garments | Two truths |
| Change the output, forget the source | Cloud consoles, design files | Drift; the next run undoes it |

Edits of the output can be written back into a program: [Sketch-n-Sketch][sns] made 16 example drawings without
typing. I found no wide use.

## Conditions, as claims that could be wrong

They come from the cases above, so only another field can test them. All scores are **[inference]**.

| # | A source wins only if | It would be wrong if | Boards |
|---|---|---|---|
| 1 | Content can be judged without its place | A field where place is the content went over to typed source | **Half.** The circuit can. The copper cannot: length, width and return path are place |
| 2 | The default is right for most things: hand corrections on under about one in six | Wide use with more | **No.** 17 of 43 targets passed, and by one reading of the pictures 9 would be accepted (`one-source-many-boards.md`). Three of those 9 were put to the written list of `bench/retarget.toml` later, and each misses two to four points |
| 3 | Users take a different result that is as good | A source won by copying hand work exactly | **Half.** Looks can give way. Connectors, currents and the enclosure cannot |
| 4 | The thing is made again many times, by change or in variants | A win where most things are made once | **Mostly no, in public projects.** Of 188 revisions with a physical change in 71 KiCad projects, one kept its circuit and changed size, by 0.9 mm, and 15 did if a fifth of the circuit may differ. 39 were laid out again (`reuse-and-variants.md`). For companies it is not known |
| 5 | Corrections have names and survive a new run | A win where they are lost each time | **Half.** Parts, pins and nets have names. Tracks do not, and nobody has shown it |
| 6 | Going round the source is slower, or is forbidden, or comes back | A win with a quicker way round, and no drift | **Mostly no.** KiCad alone disturbed less on all four revisions, tried once each. It was quicker than the pkidl source on three (7, 14 and 10 minutes against 39, 19 and 16) and slower on one (8 against 4). A run of 79 minutes was of another tool, for changes in words (`bench/README.md`) |
| 7 | A fault is found without looking | A win where only the eye can judge | **Half.** Rules and connections, yes. Current and return paths, in part. Good sense, no |
| 8 | Its users already read and write text | Drawers changed over in numbers | **No**, for people who draw boards. Yes, if a program or a programmer writes it |

**Counted against me.** Infrastructure as code fails 6 and is used by nearly everyone asked, so 6 may decide only
whether a source stays true. LilyPond passes 1, 5 and 8 for its own users and did not win publishers; habit may
explain more than any condition here. And 8 matters less if a program writes the source.

**What would change the scores.** Count the hand corrections on each accepted board, per part and per net. Under one
in six, condition 2 is met. How often public boards are made again has since been counted in
`reuse-and-variants.md`: seldom as a new shape, more often as shared circuitry in another board (34 of 81 related
pairs). The count for companies is still missing.

## What matters most for boards

**Should there be a readable source for a circuit board?** Yes for what the drawing cannot hold. Not shown for the
drawing itself. **[inference]**, from these:

1. **The circuit and its needs are like notes; the copper is like engraving.** Sources did well at the first kind,
   ladder apart, and fully replaced the second only on the Dutch terms.
2. **For shape, the winner is recorded by drawing.** Parametric CAD, BIM and the best constraint builder let people
   drag and keep the relation. A board language that can only be typed follows OpenSCAD, whose own users find placing
   hard.
3. **Full automation came by changing what is asked for.** Boards may give up looks, but not fit or current. So the
   source must say which is which, for each thing.
4. **Corrections need a home of their own,** beside the source, attached to names, with a report when one no longer
   fits. Without one they become numbers in the source, as the words arm of the benchmark did, or are lost.
5. **People will edit the board.** About half the cloud teams asked do it several times a week. A source that cannot
   take the edit back, or say "this is now yours", will be out of date.
6. **One source for many is the best case for making boards from text,** and it is narrow. It paid where the family
   was foreseen, as in sizes; an unforeseen change often means building the model again.
7. **A source earns its keep by a check or a repeat, not by being text.** 48% of the models Davis measured explain
   nothing.

**What it should say:** what each thing is for; what must hold, with its number (current, spacing, position of a
connector) and why; what is fixed, by whom; what may give way first; what changes between members of a family. **What
it should not say:** where each track goes. That belongs to the board, or to a separate list of corrections.

This argues for a source that first *checks* a board, drawn by anybody, and makes only the parts where the default is
good enough. It argues against one that must own the whole board, but does not prove that impossible: the Dutch map
was done, with over 200 special cases.

## What I could not get

- Eckert's papers on knitwear and Control Engineering's PLC surveys (fetches refused); Petre's 1995 paper on reading
  graphics; Aberdeen's report of 2007; the publishers' survey.
- Any share of CAD users who write code, of diagrams touched up by hand, or of scores published from text.
- Any timed study of *revising* a real document, part or score from source against by hand. I found that tested only
  for small interface layouts.
- Whether the Dutch map's lettering is automatic today.
- Accounts of giving up a source and going back to drawing. So this survey leans towards successes.

[weis]: https://www.shapr3d.com/history-of-cad/parametric-technology-corporation
[davis]: https://www.danieldavis.com/papers/danieldavis_thesis.pdf
[oscad]: https://arxiv.org/pdf/2408.01796
[thing]: https://inria.hal.science/hal-01263171/document
[topo]: https://comrob.fel.cvut.cz/papers/ecmr25cad.pdf
[knauff]: https://www.sci.utah.edu/~macleod/latex/knauff2014.pdf
[djb]: https://blog.cr.yp.to/20201206-msword.html
[mit]: https://www.latex-project.org/publications/2018-01-FMi-CI-Journal-28454894_as_submitted.pdf
[mittalk]: https://www.latex-project.org/publications/2016-07-FMi-TUG-alice-goes-floating-slides-with-notes.pdf
[css]: https://almanac.httparchive.org/en/2022/css
[cms]: https://almanac.httparchive.org/en/2024/cms
[apple]: https://developer.apple.com/forums/thread/833012
[uxr]: https://arxiv.org/pdf/2302.11845v1
[z12]: https://www.cs.auckland.ac.nz/~clemens/page/publications/Zeidler-2012-GridVsConstraint.pdf
[z13]: https://www.cs.auckland.ac.nz/~lutteroth/publications/ZeidlerEtAl2013-ALEEvaluation.pdf
[ff25]: https://firefly.ai/state-of-iac-2025
[ff26]: https://www.firefly.ai/blog/the-agentic-era-widened-iacs-maturity-gap-our-2026-research-proves-it
[nsync]: https://arxiv.org/pdf/2510.20211v1
[tfd]: https://developer.hashicorp.com/terraform/tutorials/state/resource-drift
[tfi]: https://developer.hashicorp.com/terraform/language/meta-arguments/lifecycle
[struct]: https://docs.structurizr.com/as-code
[pin]: https://graphviz.org/docs/attrs/pin/
[petre]: https://people.cs.gmu.edu/~tlatoza/teaching/swe795s17/paperSummaries/When_Visual_Programs_are_Harder_to_Read_than_text.pdf
[lily]: https://lilypond.org/doc/v2.24/Documentation/essay-big-page
[mutopia]: https://github.com/MutopiaProject/MutopiaProject
[ue]: https://lists.gnu.org/archive/html/lilypond-devel/2014-05/msg00059.html
[tweak]: https://lists.nongnu.org/archive/html/lilypond-user/2013-11/msg00869.html
[engraver]: https://github.com/openlilylib/edition-engraver
[cd]: https://www.controldesign.com/control/plcs-pacs/article/55304816/the-power-of-ladder-diagram-in-programmable-logic-controllers
[fizz]: https://www.cs.ubc.ca/~rtholmes/papers/cola_2022_fronchetti.pdf
[knit]: https://homes.cs.washington.edu/~ztatlock/599z-17sp/papers/knitting-mccann-siggraph16.pdf
[munk]: https://munkschool.utoronto.ca/media/5065/download
[fs]: https://freesewing.eu/docs/about/
[garment]: https://arxiv.org/pdf/2306.03642
[kad]: https://repository.tudelft.nl/file/File_ceacf7db-7148-49f5-9c95-c813cb9adcbd
[kad11]: https://kartographie.geo.tu-dresden.de/downloads/ica-gen/workshop2011/genemr2011_Stoter.pdf
[osm]: https://lists.openstreetmap.org/pipermail/dev/2018-May/030223.html
[nbs]: https://www.designingbuildings.co.uk/wiki/NBS_National_BIM_Report_2020
[bd]: https://www.bd.gov.hk/doc/en/resources/codes-and-references/code-and-design-manuals/BIMGBPS_e.pdf
[belg]: https://orbi.uliege.be/bitstream/2268/205198/1/CAAD%2017%2042%20Article_final.pdf
[sns]: https://arxiv.org/pdf/1907.10699
