## Write down the needs

The board is made from a list of its needs by a compiler, the command `compile`. Read `needs-guide.md`
first. Write `needs.toml` as the board's designer would, for the board that is wanted now, compile it,
read what the compiler says, look at the board, and change the list again:

```sh
compile needs.toml --places                            # only the places, in a minute or so
compile needs.toml -o finished.kicad_pcb               # the finished board, filled and checked
kicad-cli pcb render --side top -o top.png finished.kicad_pcb           # or bottom
```

`finished.kicad_pcb` has to be what `compile` makes of `needs.toml`, with nothing edited in it
afterwards. Both are looked at: the list is compiled again, with the inputs as they were given,
and it is told whether the same board comes of it. Keep `finished.compiled.json`, which `compile`
writes beside the board and needs for that.

Write needs, and not an arrangement. Say what has to be so of the finished board whoever draws it, and
why. Leave where the parts go to the compiler, and the tracks and vias too. Which edge, which way up and
which face are for what something outside the board fixes, an enclosure or a mating connector say.
Where a board is not good enough, ask which need of it you have not written down, and do not use a need
to put a part where you would have it.

A compile can take 15 minutes. A command is stopped after two minutes, or after as long as you ask
for, which is ten minutes at the most: run a longer one in the background and wait until it has
ended. Whatever still runs when you finish is lost.
