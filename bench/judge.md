# Compare finished boards with an engineer's

Each directory here but `reference/` holds one layout of the same circuit: `top.png`,
`bottom.png`, `front-copper.svg` and `back-copper.svg`. `reference/` has the same views of
a layout an engineer made. `brief.md` says what the board is for and the currents it
carries. Every layout has every connection made and passes the design rules, so do not
check for either.

Where `brief.md` lists changes, the layouts are revisions, and in place of `reference/` there
is `before/`, the board before them. Then raise as well a change that was made badly, and
whatever was moved or drawn again without need.

For each layout, list what an experienced engineer would raise in review, against the
brief and beside the reference. A layout that differs from the reference and is as good
has nothing to raise. Look at where the parts are, how power and ground are carried, how
signals run, heat, and whether it can be assembled, read and used. Give each finding one
grade:

- `critical`: the board would not work, or not safely
- `warning`: it would work, and should be changed before it is made
- `note`: a small thing

Say where each is, and what in the picture shows it. Then say which layout you would send
to fabrication, and the one reason that decided it.

Write `judge.json`: `{"<directory>": [{"grade", "where", "what"}, ...], "choice":
"<directory>", "because": "..."}`. A layout's score is 0.9 for each note, 0.7 for each
warning and 0.1 for each critical, multiplied together.
