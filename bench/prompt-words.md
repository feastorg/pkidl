## Make the changes in words

There is a tool here for changes to a finished board, `words`. Read its guide, `writing.md`,
first. Write the changes as a change file, `changes.change`, and keep it there. The board they
are made to is `before.kicad_pcb`. `finished.kicad_pcb` has to be what `words put` makes of
`before.kicad_pcb` and `changes.change`, filled by KiCad, with nothing else edited in it:

```sh
words put before.kicad_pcb changes.change --footprints footprints -o finished.kicad_pcb
kicad-cli pcb drc --refill-zones --save-board --severity-all --format json \
  -o finished-drc.json finished.kicad_pcb       # fills the pours, saves the board, checks it
kicad-cli pcb render --side top -o top.png finished.kicad_pcb           # or bottom
```

Look at the board that comes out before you hand it in. Each `put` makes the board anew, so
have KiCad fill and check it again after the last one.

`put` can take some minutes. A command is stopped after two minutes, or after as long as you
ask for, which is ten minutes at the most: run a longer one in the background and wait until it
has ended. Whatever still runs when you finish is lost.
