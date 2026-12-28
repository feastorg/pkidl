## Change the source

The board is made from its source by a compiler, the command `compile`. Read `source-guide.md`
first. Change `board.py` as its designer would, for the board that is wanted now, compile it, read
what the compiler says, look at the board, and change it again:

```sh
compile board.py --places                            # only the places, in a minute or so
compile board.py -o finished.kicad_pcb               # the finished board, filled and checked
kicad-cli pcb render --side top -o top.png finished.kicad_pcb           # or bottom
```

`finished.kicad_pcb` has to be what `compile` makes of `board.py`, with nothing edited in it
afterwards. Both are looked at: the source is compiled again, with the inputs as they were given,
and it is told whether the same board comes of it. Keep `finished.compiled.json`, which `compile`
writes beside the board and needs for that.

Use the language. Say where a part goes by what it belongs to: a part, a pin, an edge, a row.
Leave the tracks and vias to the compiler. Give a point or a coordinate only for what something
outside the board fixes, an enclosure or a mating connector say, and write the reason beside it.
Where a board is not good enough, change what the source says of it before you draw anything
yourself.

A compile can take 15 minutes. A command is stopped after two minutes, or after as long as you ask
for, which is ten minutes at the most: run a longer one in the background and wait until it has
ended. Whatever still runs when you finish is lost.
