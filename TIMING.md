# Firmware timing

Run from the repository root with Python 3.11 or newer. The analyzer uses
the standard library and the existing assembler and cycle model.

```sh
python tools/timing.py examples/bridge.asm
python tools/timing.py examples/bridge.asm --contract contracts/bridge.json --report bridge.md --json bridge.json
python tools/timing.py examples/bridge_fast.asm
python tools/timing.py examples/fast.asm --stretch 80 --listing
python -m tools.timing_study reports
python -m pytest -q tests/test_timing.py
```

The old bridge command should exit 1. A failed or missing check gives 1,
invalid input gives 2, and a completed analysis with no failed check gives 0.
UNCHECKED means no contract was supplied. The bundled examples pick up
their matching contracts automatically. Both bridge images share the same
checks. Use an explicit contract for a copy elsewhere.

The summary reports the worst witness for each check. Use the Markdown
listing to locate its PC and the JSON timeline to inspect that tick.
The JSON also records the effective stimulus, normalized source and image
hashes, issue ranges, branches, FIFO activity, data latches, enables, sample
values, pending waits and deadline slack. The image hash covers OD followed
by the 256 payload bytes. Source hashing uses UTF-8 text with normalized LF.
A PASS covers only the specified observations. Always read the terminal
state, static diagnostics and any late arrivals. An application may tolerate
a late PER after clock stretching, or require zero late arrivals explicitly.

## Edge convention and execution audit

RUN acceptance is tick 0. First issue is tick 1. Tick numbers in the VCDs
have a different origin. The bridge offsets below use the **captured input
fall** as zero. The sample at edge t sees F2 from before that edge, hence
the pin level captured at t-2. For RISE/FALL the previous level is t-3.
A negative capture time refers to the idle host setup before RUN.

The implementation sources are [sequencer_engine.v](src/sequencer_engine.v),
[project.v](src/project.v), [SPEC](SPEC.md), [asm.py](tools/asm.py) and
[sim.py](tools/sim.py). The audit found no conflicting timing behavior in
the examined instructions. In particular CONFIG can change only in READY,
so it cannot change a running FIFO decision on the same edge.

| Operation | Cost in rising edges and visible effect |
|---|---|
| NOP, CLRR, R2T, T2R, CLRQ, SETQ, B2Q, LIT including LX/LY | One. Changes take effect at retirement. |
| D n | Assembler encodes n-1. Occupies n edges including issue and retirement, 1 through 4096. |
| MARK | One. Sets the timing origin to retirement. |
| AT n, PER n | Retire at max(issue, anchor+n). PER moves the origin to actual retirement. Age saturates at 4095. Full elapsed time is retained for diagnostic slack. |
| PIN, Z, LO, HI, OUTL, OUTH, OUTQ, OUTB | One. Latch and output enable update on that edge. Driving OD high releases the pad. |
| V, E, APPLY (A200) | One each. V and E stage only. APPLY commits both P banks atomically with the OD mask. |
| SENSE, GET, INL, INR | SENSE selects an action. The three sampling actions retire in one edge, using the earlier capture. |
| LOW, HIGH, RISE, FALL | Retry until synchronized level or edge matches. One to indefinitely many edges. |
| BR, J, JB, JNB | One on either path. No delay slot. |
| DX, DY | One. Decrement modulo 256, branch if result nonzero. Initial zero gives 256 decrements if the body preserves the counter. |
| CALL, RET | One. Save PC+1 or pop. Two entries. Overflow and underflow fault on that edge. |
| PULL | One when available. Empty retries with CFG bit 0 set, otherwise faults. |
| PUSH | One. Full RX sets error bit 4 and either faults with CFG bit 1 set or drops the byte. No wait. |
| HALT | One. READY retains pads. An unused assembled word is HALT. |
| TRAP, illegal word | One. Fault releases pads. The assembler rejects illegal encodings before analysis. |
| STOP, reset | Host STOP takes precedence on acceptance and clears execution. RUN can reuse the image. Asynchronous reset releases pads and invalidates the image. A new load is required. |

The dynamic observer uses the existing simulator with decoded host setup,
pre-edge sensing and post-edge outputs. It classifies held instructions
explicitly, so a branch to itself can retire every edge. A fault entry in
the timeline records the attempted instruction and the edge of the fault.
A missed timing target is a diagnostic even when the device has no error.
Slack is anchor+n minus first issue. A negative value measures lateness.
AT 0 and PER 0 can therefore show negative slack even on the earliest issue.

## What can be bounded

The static pass decodes assembled words without running the simulator.
It follows PC wrap, X/Y, the return stack, FIFO occupancy and configuration
from a fresh RUN with the declared TX prefill and empty RX. It assumes no
host traffic, reset or FIFO service. It splits unknown B, Q and T tests
both ways, so some paths may be infeasible. Each path propagates the early
and late time and age through waits, MARK, AT and PER. Those transfers are
monotone for a fixed instruction path. Every waiting action can succeed
on its first attempt in this abstraction. Optional wait caps are inclusive
attempt counts keyed by decimal PC, with "*" as the fallback. They are
assumptions on sense actions, never timeouts added to the device.

A reachable uncapped wait or empty blocking PULL prevents a finite guarantee
in this model. A repeated abstract control state or the visit cap (default
50,000, set with --limit) prevents exhaustive exploration. A possible cycle
may be infeasible. It is reported even when another path is unbounded.
Only bounded or conditional results provide an overall upper endpoint.
Per-PC and terminal ranges summarize explored paths, including faults.
A bounded terminal time alone does not guarantee success. A dynamic horizon
ends observation only. It cannot prove deadlock.

## Contracts

A minimal example for a six-tick bus turnaround follows.

```json
{
  "assumptions": "P0 must remain released until tick 6.",
  "scenario": {"cycles": 40, "inputs": [[5, "P4", 0]]},
  "rules": [
    {"name": "turnaround", "from": "RUN", "to": "enable P0", "min": 6},
    {"name": "one halt", "kind": "count", "from": "HALT", "min": 1, "max": 1}
  ]
}
```

Use a program containing D 5, LO P0 and HALT on separate lines. Bounds
are inclusive. At least one of min or max is required. A count margin is
in events, other margins are in ticks. The witness is the start and end
tick, or zero and the observed count. Unmatched pairs and missing timing
observations are reported as MISSING. Counting zero events is intentional.

| Kind | Meaning |
|---|---|
| pair (default) | Match ordered from and to streams by index. Equal cardinality required. |
| period | Adjacent differences in the from stream. |
| setup, hold | For each from edge, distance to preceding or following to event, including coincident changes. |
| count | Number of selected from events. |

A selector is an event string or a slice such as
`{"event":"sample INR P4","start":2,"step":8}` for D2 across frames.
Indices are zero-based with Python slice semantics and optional exclusive
stop. See the event index in --listing for observed selectors.

- Opcodes, @ followed by decimal PC, issue BR, issue @12, anchor, late AT,
  late PER, FAULT and host commands identify execution events.
- write OUTH P1 includes unchanged writes. rise P1, fall P1 and edge P1
  describe latch changes. Interpret these alongside enable P1 and release P1.
  A released open-drain pin needs a pullup. Analog threshold times are outside this model.
- sample INR P4, sample FALL P4 and similar events are inferred physical
  capture ticks. The successful attempt is recorded for waits.
- scenario accepts cycles, cfg (default 3), tx (up to eight bytes), inputs
  as [tick, pin, level] applied before that edge, and commands as [tick,
  STOP/RUN/CLEAR/RESET]. The reset marker models assertion at the boundary
  and ends the loaded image. Use a fresh run after reset. Defaults are
  released P pins pulled high and I pins low. Host commands are decoded
  events, excluding serial transport time. At most one per edge.
- Optional peer names select example stimuli from [timing_cases](tools/timing_cases.py).
  The bridge uses rate as percent of nominal, phase and idle in clocks,
  requests and responses as byte arrays, and extra as integer SPI response
  delay. available P2 is the peer's first valid pre-edge input. The i2c
  peer takes stretch in ticks. The onewire peer models presence and idle
  high read slots. None of these stimuli models pad physics.
- [Example contracts](contracts) specify engineering checks on these
  fixtures, including selected sample windows. They are separate from
  the decoder and are not protocol standards or a compliance suite.

## Bridge interpretation

FALL P4 retires at +2. MARK retires at +3. AT 59 retires at +62,
then GET reads the capture at +61. The one-edge branch leaves LO P5
at +65. A scheduled AT n followed by a sense samples at 3+n+1-2.
The eight data captures are 313, 521, 729, 938, 1146, 1354, 1563
and 1771. The stop check is at 1944. A bad stop branches to TRAP 5.

The original stop write follows AT 1937, the corrected one AT 1935.
Subtract the +65 start from +1941 or +1939 to obtain 1876 or 1874.
Each next transmit start tracks a fresh request. Thus continuous stop
time equals captured spacing minus that prefix. A successful midpoint
decode can coexist with a short final interval. A full nominal bit takes
ceil(24,000,000 / 115,200) = 209 ticks. The corrected minimum request
spacing is 1874 + 209 = 2083. The separately scheduled drain and final
high to HALT have their own checks. The peer must supply pacing.

| Rate | Extra idle ticks per frame | Stream stop range |
|---|---:|---:|
| -2% | 0 | 251–252 |
| -1% | 0 | 230–231 |
| nominal | 0 | 209–210 |
| +1% | 21 | 209–210 |
| +2% | 42 | 210–211 |
| +1% | 0 | 188–189, fails |
| +2% | 0 | 168–169, fails |

The five accepted profiles are tested choices. They are not a proof for
every phase or every real oscillator. For constant fractional frame times,
require floor(10 bit times + idle) >= 2083 on the capture grid.
SPI select asserts at +1950. The bit loop costs ten ticks, including
one DX. The leading edge follows the MOSI write by three ticks, the next
write follows by seven. High and low each last five ticks within the byte,
giving 2.4 MHz. INL retires two ticks after the rising edge. CS releases
at +2036 and the next FALL first issues at +2042. Subtract these from
2083 for 47 and 41 ticks. The +2% unpaced case can leave zero rearm gap.

The target changes MISO half a core period after launch plus extra whole
ticks. Four added ticks leave 0.5 tick (20.83 ns) before capture.
Five are too late, returning AA instead of 55 without a hardware fault.
A missing target can look like FF. Timing checks need a declared data-valid
assumption, and payload correctness needs a separate oracle.

## Independent replay and sensitivity

With the original Bridge_RTL_Evidence.zip and Bridge_Gate_Evidence.zip
together in a directory, run the following command.

```sh
python -m tools.timing_evidence /path/to/archives comparison.json
```

The reader checks both pinned ZIP digests and their manifests. It replays
only recorded external inputs, clock and reset into the original cycle
model. Top-level output vectors are compared at every recorded rising edge
after the host's eight-edge CS tail (five execution edges after acceptance).
It also regenerates 80 matrix batches and compares bytes and six timing
ranges, 11 zero-reply stop cases and the aperture probes. The two archive
summaries must agree. VCD replay checks externally visible behavior.
PC, retirement and internal slack remain model observations.
See [RTL CI](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51731983998)
and [gate CI](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51794528941).

The mutation tests shorten stop, overrun AT, move an RX sample, extend SCK,
remove a loop iteration, block on an input, overflow the stack and enable
a pad prematurely. Each has an explicit diagnostic or rule. An unexercised
branch, wrong payload with identical timing, or unsafe enable without a
turnaround requirement can escape observed checks. The model cannot replace
STA, extracted delay simulation, electrical signoff, metastability analysis
or measurements at the board.
