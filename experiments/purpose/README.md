# Does writing down what a board is for find faults?

Question 1 of [`docs/design/is-it-possible.md`](../../docs/design/is-it-possible.md), where the rules were set down before any
board was looked at. Run on 2026-12-26 with `claude-opus-5-6` as every reader, writer and grader.

- `faults.json`: the 67 faults of 16 boards, each with where its maker, or the next revision, says so.
- `results.jsonl`: a row for each fault, way and run. Run 0 is the trial on two boards, and does not count.
- `pages/`: the pages of purpose. Each was written from the maker's description and the parts list, by a writer who had seen neither the faults
  nor how the board is wired. They may be wrong in places.
- `checklist.txt`: the general list.

The boards' files are not here, being other people's. Nor are the readers' other findings, which their makers have not confirmed.

## Results

Fourteen boards, 59 faults, two runs with fresh readers and fresh pages.

| Faults found | Files alone | Checklist | Page |
|---|---|---|---|
| Run 1, of 59 | 29 | 35 | **36** |
| Run 2, of 59 | 32 | 33 | **40** |
| **Both, of 118** | 61 | 68 | **76** |
| Seen in the files alone, of 34 | 33 | 32 | 31 |
| Needs a data sheet, of 38 | 23 | 26 | 28 |
| **Needs what the board is for, of 38** | **5** | 10 | **17** |
| Needs a measurement, of 8 | 0 | 0 | 0 |
| Other findings judged false | 4 | 5 | 2 |
| Other findings judged true | 172 | 171 | 222 |

By board, over both runs, the page did better than the files on 7 and worse on 1, and better than the checklist on 7 and worse on 2.

**By the rule it is a yes**: 25 % more than the files alone, where a fifth was asked; 12 % more than the checklist, where a tenth was; better on more
boards than worse against each; and no more false findings. The first run alone was in between, and the rule had it run again.

**Is it only one more pair of eyes?** The page had a writer as well as a reader. Two readers of the files alone, taken together, found 35. One reader with a page found
36 in one run and 40 in the other.

## What it does not show

- The numbers are small. Seven boards against two could be chance about one time in five.
- Who sorted the faults knew them. That the page helps most where purpose is needed was expected, and the sorting was made before the runs, but by one judgement.
- The pages were written in minutes from what makers had published. A designer would know more, and might not write it down.
- Fifteen of the 59 were found by nobody.
- One board was recognised by all its readers, and another by one. They say that they used nothing they remembered.
- "True" is one grader's word, and the same fault is counted for each list that has it.
- Most makers are hobbyists, and those who publish errata are not typical.
