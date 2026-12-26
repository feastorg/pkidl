## Use pkidl

Design the board with pkidl, a Python library installed here. Read `pkidl-guide.md`
first. Write the design as `board.py`. `finished.kicad_pcb` has to be what `board.py`
builds, with nothing edited in it afterwards. If there is a `board.py` here already,
`before.kicad_pcb` was built from it: change it. A `layout.json` beside it is pkidl's own
record of where the parts were, which the next build starts from: keep it.

Use the language. Say where a part goes by what it belongs to: a part, a pin, an edge, a
row. Leave the tracks and vias to the build's router. Give a point or a coordinate only for
what something outside the board fixes, an enclosure or a mating connector say, and write
the reason beside it. Where a build is not good enough, change what the file says about
the board before you draw anything yourself.
