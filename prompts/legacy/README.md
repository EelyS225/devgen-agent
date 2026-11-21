# Bundled modeling prompts

These six files are copied byte for byte from `DevGen_Core/prompts` in the
original workspace: `system.txt`, `step0.txt`, `step1.txt`, `step2.txt`,
`step3.txt`, and `two_examples.txt`.

`prompt_builder.py` reads this directory so a standalone clone does not need
the old DevGen_Core project. The original files outside this repository are
unchanged. Stage adapters, extraction boundaries and output protocols remain
in `prompt_builder.py` and the other files under `prompts/`.
