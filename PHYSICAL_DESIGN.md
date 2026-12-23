# What the layout run tells us

These figures belong to [b3e0345, run 46642848199](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/46642848199).
[The extraction log](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51402739741/job/158826085508)
checks the commit inside the saved submission before reading its
resolved configuration, statistics and post-route timing reports.

The project fits the 8 × 4 IHP CMOS5L allocation at the requested
41.666 ns period. The measured floorplan is 1,724.16 × 710.64 µm.
Clock tree synthesis and LVS ran. Both custom SDC file fields were
unset. This build uses flow timing assumptions, including the default
I/O constraints. It does not model the full external board.

## Area and routing

| Stage | Quantity | Value |
|---|---|---:|
| Synthesis | Mapped cell area | 224,497.413 µm² |
| Synthesis | Sequential cells | 122,178.067 µm² |
| Synthesis | Remainder by subtraction | 102,319.346 µm² |
| Placement | Early GPL utilization | 19.876% |
| Placement | Target density in the resolved configuration | 60% |
| Final statistics | Standard-cell area | 284,137 µm² |
| Final statistics | Core area | 1,208,170 µm² |
| Final statistics | Standard-cell utilization | 23.5179% |

The early estimates in [test/README.md](test/README.md) came from
different synthesis experiments. The sequential number includes all
registers, not just the 2,048 instruction bits. Comparing the final
standard-cell area with the synthesis total includes changes made by
physical implementation, such as clock and timing repair buffers.

In the [GDS log](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/46642848199/job/142626229419),
search for `GRT-0096`. Demand was 161,704 of 681,091 routing resources
(23.74%), with zero overflow. Metal2 used 27.14%, Metal3 30.75% and
Metal4 11.56%. Metal1 had no global routing resources assigned. These
are global routing estimates. A full metal-fill or local density map
answers a different question.

## The short path is worth watching

| Nominal RC corner | Worst setup, ns | Worst hold, ns | Max slew / fanout / capacitance counts |
|---|---:|---:|---:|
| Fast, 1.32 V, −40 °C | +31.550106 | +0.101205 | 0 / 209 / 25 |
| Typical, 1.20 V, 25 °C | +28.146782 | +0.277512 | 2 / 209 / 22 |
| Slow, 1.08 V, 125 °C | +20.301589 | +0.592266 | 27 / 209 / 18 |

In the slow corner the path from `_18884_` to `_18924_` arrives at
21.836859 ns against 42.138447 ns required. In the fast corner the
short path from `_19154_` to `_19180_` arrives at 0.719983 ns with
0.618778 ns required. The first fast setup path ends at `uo_out[7]`,
the host IRQ. See `55-openroad-stapostpnr/<corner>/max.rpt` and
`min.rpt` in GDS_logs. The table uses unrounded metrics where available.

The earlier [20ce041 build](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/46054023465)
has identical RTL. Its netlist maps the corresponding setup endpoints
to PC bit 1 and X bit 2, and the hold endpoints to input sample stages
for P5. Instance labels can move between builds. Check the final netlist
before using that earlier mapping for an engineering change.

The timing checker reports no setup or hold violations. Slew and
capacitance warnings remain, and the metrics contain fanout violations.
Review the individual nets and constraints in each corner’s `checks.rpt`
before treating them as acceptable or changing drive strengths. Positive
slack alone doesn’t settle this. The summary also cannot establish that
every external path has an appropriate constraint.

Final route DRC, Magic DRC, antenna, power grid and LVS error counts were
zero. Netgen found a unique match. The internal KLayout DRC and XOR
switches were off. The [separate precheck](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/46642848199/job/142675888281)
ran KLayout’s main rule table and passed. Do not infer a separate XOR run.

## Why the instruction store stayed put

[project.v](src/project.v) decodes the low three PC bits across sixteen
banks of eight words, then selects the bank with the other four bits.
The decoder sees the instruction during the same cycle. There’s no
prefetch queue to empty on a taken branch. Reset clears every word.
Those properties are visible in the source and the lockstep test.

A real alternative is the [Tiny Tapeout 256 × 16 single-port SRAM](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example).
The macro measures 236.8 × 118.78 µm, about 28,127 µm² before routing
clearance. The current 7-bit PC would use half the rows with address
bit 7 tied low. Loading and execution are mutually exclusive, so the
port count works. The timing is harder. The SRAM takes a clocked address
and returns data after that edge. Feeding it the current PC directly
would delay instruction availability. A candidate has to present the
next PC in time or account for fetch stalls on branches, returns, waits
and the first instruction of RUN. It also needs an explicit answer for
reset, since the array has no equivalent bulk-clear port.

The reference design registers signals, ties A_DLY high, disables BIST
and extends Metal4 power stripes across the macro. A fair comparison
needs the matching libraries and views, a routed layout, power checks,
LVS, precheck and the same pin traces. Subtracting macro area from all
sequential area would exaggerate savings. Larger queues might help
streaming, and edge capture might help measure unknown timings. Neither
solves a measured limit in this eight-byte demo. Keep the current store.

## Recheck a build

With authenticated GitHub CLI access, run from the root while artifacts
remain available.

```sh
gh run download 46642848199 -n tt_submission -n GDS_logs -D evidence/baseline
python tools/build_evidence.py evidence/baseline --sha b3e03456c63886e9b58bbc3c84f8c14325fd1dea
gh run download 46642848199 -n precheck_reports -n gatelevel_test_results -D evidence/checks
```

The original uploaded tt_submission ZIP digest is
`f787d3debbe25eb92d34f55a711c053b56c7a9d73cfd45a76cfccf8be686fd02`.
Repacking its extracted contents changes that digest. Keep the run ID,
commit and archived files together. A new build gets its own measurements.
