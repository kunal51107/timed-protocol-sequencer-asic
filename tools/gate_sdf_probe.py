"""Probe raw post-route SDF on the real netlist. This is not a bridge pass test."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile

from gate_inputs import TOP, PDK, NETLIST, ROOT, digest

LOGS = "56410546777553c0fdcb22bdc4a4a0cbf081b9fc6024668f5121fed87407eacb"
CORNERS = {
    'nom_fast_1p32V_m40C': '5003afe9fac2b76ec0e1eadfdc362a78b2e338e17c40c8712bd57d3fe088334a',
    'nom_typ_1p20V_25C': 'e49ab685e04ff3e28b0ae2c0bc4b579994e637e79d8c18ecadd700fafde16171',
    'nom_slow_1p08V_125C': '36b081a8cd219e8f27974b657f4166c00cb55e0193315d01298d9aa65fa8cc62',
}
WORK = ROOT/'sdf-results'
TB = """`timescale 1ps/1ps
module sdf_probe;
  reg clk=0, rst_n=1, ena=1;
  wire [7:0] uo_out, uio_out, uio_oe;
  tt_um_kunal_timed_protocol_sequencer dut(
    .clk(clk), .rst_n(rst_n), .ena(ena), .ui_in(8'h10), .uio_in(8'hff),
    .uo_out(uo_out), .uio_out(uio_out), .uio_oe(uio_oe));
  always #20833 clk=~clk;
  always @(uo_out[5]) $display("READY_TRANSITION ps=%0t value=%b", $time, uo_out[5]);
  initial begin
    if (!$test$plusargs("no_sdf")) $sdf_annotate("corner.sdf", dut);
    #100 rst_n=0;
    repeat (6) @(negedge clk);
    if (uio_oe!==0 || uo_out!==0) $display("RESET_UNRESOLVED");
    rst_n=1;
    repeat (8) @(negedge clk);
    $display("PROBE_END status=%h oe=%h",uo_out,uio_oe);
    $finish;
  end
endmodule
"""


def execute(label, args, timeout=180):
    log = WORK/(label+'.log')
    with log.open('wb') as f:
        try:
            rc = subprocess.run(args, cwd=WORK, stdout=f, stderr=subprocess.STDOUT,
                                timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    lines = log.read_text(errors='replace').splitlines()
    print('COMMAND', label, ' '.join(str(a) for a in args), flush=True)
    markers = ('warning', 'error', 'unable', 'not supported', 'unsupported', 'sorry',
               'not found', 'failed', 'not implemented', 'invalid', 'assertion', 'omitting')
    diagnostics = [s for s in lines if any(t in s.lower() for t in markers)]
    kinds = Counter(re.sub(r'\d+', '#',s[:96]) for s in diagnostics)
    transitions = [s for s in lines if s.startswith(('READY_TRANSITION','PROBE_END','RESET_UNRESOLVED'))]
    result = dict(returncode=rc, log_bytes=log.stat().st_size, log_lines=len(lines),
                  diagnostics=len(diagnostics), examples=diagnostics[:4], top=kinds.most_common(8),
                  counts={s:sum(s in line for line in lines) for s in
                          ('SDF ERROR', 'SDF WARNING', 'COND not supported',
                           'TIMINGCHECK not supported','Could not find net',
                           'Timing checks are not supported','Unable to match')},
                  pins=transitions, tail=lines[-3:])
    print('SDF_PROBE', label, json.dumps(result,sort_keys=True), flush=True)
    return result


def main(archive, selected):
    if not __debug__:
        raise RuntimeError('Run with input verification enabled')
    assert digest(archive.read_bytes()) == LOGS
    nl = ROOT/'test/gate_level_netlist.v'
    assert digest(nl.read_bytes()) == NETLIST
    WORK.mkdir(exist_ok=True)
    (WORK/'sdf_probe.v').write_text(TB)
    ref = Path(os.environ['PDK_ROOT'])/PDK/'libs.ref'
    models = [ref/f'sg13cmos5l_{lib}'/'verilog'/f'sg13cmos5l_{name}.v'
              for lib,name in [('io','io'),('stdcell','udp'),('stdcell','stdcell')]]
    compile_result = execute('compile',['iverilog','-g2012','-gspecify','-ginterconnect','-Ttyp',
                                       '-s','sdf_probe','-o','sim.vvp', *models, nl,'sdf_probe.v'])
    report = dict(compile=compile_result, corners={})
    if compile_result['returncode'] == 0:
        report['control'] = execute('control',['vvp','sim.vvp','+no_sdf'])
    with zipfile.ZipFile(archive) as z:
        assert z.read(f'runs/wokwi/final/nl/{TOP}.nl.v') == nl.read_bytes()
        for corner in selected:
            expected = CORNERS[corner]
            blob = z.read(f'runs/wokwi/final/sdf/{corner}/{TOP}__{corner}.sdf')
            assert digest(blob) == expected
            (WORK/'corner.sdf').write_bytes(blob)
            info = {k:blob.count(('('+k+' ').encode()) for k in ('INTERCONNECT','IOPATH','COND')}
            info['TIMINGCHECK'] = blob.count(b'(TIMINGCHECK')
            report['corners'][corner] = dict(sha256=expected, entries=info)
            print('SDF_INPUT',corner,expected,info,flush=True)
            if compile_result['returncode'] == 0:
                probe = execute(corner,['vvp','sim.vvp','-sdf-verbose'],timeout=1500)
                report['corners'][corner]['probe'] = probe
    (WORK/'probe.json').write_text(json.dumps(report,indent=2))
    print('Diagnostic inventory complete. Check warnings, annotation coverage and pin delays before any timing claim.')


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2:] or list(CORNERS))
