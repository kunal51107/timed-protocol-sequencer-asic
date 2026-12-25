# Replaying the bridge on the original routed gates

[Hardware run 51404096091](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51404096091) produced the netlist before the bridge existed. [RTL verification](bridge.md) defines the tested traffic and limits. The gate workflow reads the existing submission, checks the source commit, archive, GDS, RTL and netlist bytes, and uses the PDK revision in the submission. It never runs place and route. The gate branch is excluded from the automatic GDS push trigger.

## Local functional simulation

Start with a clean checkout of this revision on Ubuntu 24.04 with GNU Make, Python 3.11, Ciel, the GitHub CLI authenticated for read access to Actions artifacts, and the Tiny Tapeout Icarus 13.0 package. The [workflow](../.github/workflows/bridge-gate.yaml) pins the Ciel action and records the simulator package digest. For offline use, place the original, unmodified tt_submission.zip in the repository as submission.zip and skip the first command.

```sh
gh api repos/kunal51107/timed-protocol-sequencer-asic/actions/artifacts/17701890987/zip > submission.zip
export PDK=ihp-sg13cmos5l
export PDK_ROOT="$HOME/pdk"
ciel enable --pdk "$PDK" e73adb4045731ddec21634146d536380057f6a26
python -m pip install -r test/requirements.txt
python tools/gate_inputs.py submission.zip
make -C test GATES=yes clean
make -C test GATES=yes COCOTB_TEST_MODULES=bridge_tests,test,uart_tx,protocols,reload
python -m cocotb_tools.check_results test/results.xml
```

This runs all 22 tests in one process. The CI job splits the same workload into 15 existing regression tests, six directed bridge tests, and five invocations of the rate-specific matrix driver. That gives 26 executions with 22 distinct names. Each rate starts with a complete hardware reset and firmware load. The [driver](../test/gate_profile.py) consumes the original random sequence and invokes the original physical peers, monitors and assertions. No management traffic occurs during normal payload translation.

Download all gl-* artifacts into separate folders to repeat the CI comparison. The direct local command above produces one XML file instead. In that case compare the generated matrix.json and pin JSON digests with the reference file directly.

```sh
gh run download "$RUN_ID" --pattern 'gl-*' --dir results
python tools/gate_compare.py results
```

The [comparator](../tools/gate_compare.py) joins 80 batches in rate order, checks the JUnit results and identical input manifests, and compares all 26 canonical JSON hashes to [the reference](../tools/gate_rtl_hashes.json) from [RTL job 159922923598](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51731983998/job/159922923598). They cover 22 pin captures, the matrix, the original stop intervals, corrected stop envelope and sample probes. FST files include the full simulation. VCDs encode settled external observations using the same convention as RTL.

The unpaced +1% and +2% failures, one-tick-late SPI corruption and the detached target with a pull-up remain in the tests. A passing test confirms the expected failure was observed. Functional models and the 41,666 ps clock check logical sequencing. No delay-annotated, board or manufactured device claim follows from this run.

## Delay annotation is a separate qualification

After the functional workload finished on [the first gate run](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51747766917), the comparison script counted out-of-filter XML cases as executions. All 26 designated cases ran successfully. The corrected aggregator checks each required name and the PASS records in the simulation logs. A skipped required case, failure or mismatch still fails the comparison.

Run the optional simulator capability check after preparing the netlist and PDK as above.

```sh
gh api repos/kunal51107/timed-protocol-sequencer-asic/actions/artifacts/17701321911/zip > logs.zip
python tools/gate_sdf_probe.py logs.zip
```

The [probe](../tools/gate_sdf_probe.py) authenticates the routed archive and individual SDFs and checks that the final netlist equals the submitted bytes. It uses the original cell models with specify blocks enabled. The control and each PVT case exercise reset and READY on the exact netlist. The simulator uses the middle delay column within each distinct corner. The job records compiler and annotation diagnostics, coverage indicators and pin transitions as evidence. Its completion means the diagnostic ran. It does not certify an annotated bridge run. Reject incomplete interconnect, conditional paths or timing checks for timing signoff.

The first diagnostic on [the successful functional run](https://github.com/kunal51107/timed-protocol-sequencer-asic/actions/runs/51749924165) reported missing nets and requested the Icarus interconnect option. Each old probe reached its 180-second timeout. The follow-up adds `-ginterconnect`, retains `-gspecify -Ttyp`, separates the PVT corners and permits 1,500 seconds each. Specify a corner after logs.zip for a single case. The compiler reports unsupported timing checks. A delayed READY transition, even if observed, is insufficient to establish delay-annotated protocol timing.
