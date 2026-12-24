"""ZyQuality's runner, `zyq`: the Zymbol project's point of record for testing.

One module per concern, and the same ones the OCaml implementation had, so the
two could be read side by side while the port was verified against it:

    toml       the config reader            rx         the pattern subset
    compare    comparing two outputs        corpus     what the corpus knows
    engine     running one engine           consensus  do the engines agree
    golden     .expected files              suite      registered script suites
    report     what gets printed            main       the commands

Text is handled as `str` decoded with `surrogateescape`, so every byte an
engine prints survives the round trip.  Where the OCaml tool counted *bytes* —
pattern matching, globs, truncating a preview — this one counts bytes too.
"""
