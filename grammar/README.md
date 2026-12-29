# `grammar/` — programs nobody wrote

`corpus/` asks whether the engines agree about programs that are right, and
`reject/` about the wrong ones somebody thought of. A form that one engine takes
and another refuses is in neither, and neither is a right program whose shape
nobody tried: `x = 3 $ 4` ran in the browser, `v |> f(_)#?` too, and `x$!! + 1`
went on adding in the tree-walker. Everything here makes its programs from parts.

| | |
|---|---|
| `mutate.py` | a corpus program with one token taken out, put in, doubled, swapped or changed. `zymbol check` and the browser's checker have to take the same ones |
| `mutate.py --marks` | every run of one and two punctuation marks, in six kinds of place |
| `answers.py` | the mutated programs that are still programs, run: output, exit code and the words of the error, in the four engines |
| `operands.py` | every operation × every type of value, each in its own `!?` |
| `probes.py` | small programs with a golden: output, exit code and **every** diagnostic, with its place and its help |

All five are in `zyq suite`. The first four write nothing down: a difference is a
defect, and the program that shows it goes to a file of `probes/` with the
correction.

## Looking further

The gate uses one seed, so that it says the same twice. Before a release, and
after touching a parser, other seeds:

    ./mutate.py --seed 7 --count 24000
    ./answers.py --seed 7 --count 14000
    ./mutate.py --words --brief          # the words and the place of the first error too: a list to read

A new operator: one token in `WORDS` (`mutate.py`) and one line in `ONE` or `TWO`
(`operands.py`). A new type of value: one line in `VALUES`.

## What they do not see

- What the four engines get wrong together. For that there is `ZyDDT`, whose
  cells say what the answer *is*.
- Warnings, except in `probes.py`. After an error the Rust checker goes on and
  the browser's parser stops, so only the first error is comparable.
- Programs that start a command, open a file or read the keyboard: a mutated
  command could be any command, so `answers.py` leaves them out.
- Cost: `../cost/`.
