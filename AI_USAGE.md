# How this project used AI

Kunal chose the competition, supplied the existing design and set a
constraint for this round of work. A new protocol had to run on the
same hardware. The hardware checkpoint is [b3e0345](https://github.com/kunal51107/timed-protocol-sequencer-asic/commit/b3e03456c63886e9b58bbc3c84f8c14325fd1dea).

ChatGPT and Codex assisted with architecture exploration, the Verilog,
assembler, simulator and tests. The early project history doesn’t give
a reliable line-by-line account of individual authorship. The changes
on this branch include AI-written firmware, host checks, fault injection,
pin-level tests, report extraction, formal checks and documentation.
Codex also ran the existing tests, investigated failures and revised
the code. No Verilog under `src/` changed in this work.

One example shows why that distinction matters. A first draft of the
1-Wire program worked with instantaneous pull-ups. A delayed-rise test
exposed a recovery check that ran too soon. The revised zero pulse
is a microsecond shorter. The test that caught it remains in the suite.

Here, “independent peer” means that the test observes pins and implements
its own interpretation of the protocol. It doesn’t mean that a separate
person wrote or certified the model. The [verification notes](VERIFICATION.md)
link to the code and the actual runner results. Hardware measurements
and an independent human sign-off would be separate evidence.

For the [bridge experiment](docs/bridge.md), Kunal requested a pin-level
check of the feasibility lab, including a reproduction before changing
the program. Codex wrote the Cocotb peers, measured the original defect
on the 2b169e4 hardware, revised nine firmware deadlines, added timing
and recovery checks, and prepared the report using GitHub Actions logs.
The restricted timing envelope and missing-target behavior are part of
the results. This work did not include a board or gate-level bridge test.

## Firmware timing analysis

Kunal proposed the analyzer and acceptance cases. Codex audited the
instruction timing, implemented the software, contracts and tests, and
compared the cycle model against the saved RTL and functional gate
waveforms. This phase uses the original hardware and example programs.

## Firmware SPI target

Kunal specified the controller, timing and abort experiments. Codex developed
the polling firmware, blocking comparison, timing fixtures, independent pin
peer and CI checks, using the unchanged sequencer and prior gate artifact.
