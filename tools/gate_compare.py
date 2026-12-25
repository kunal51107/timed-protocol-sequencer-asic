"""Independent aggregation. A pass requires every job and each original RTL record."""
from pathlib import Path
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET

from gate_inputs import ARCHIVE, NETLIST

TESTS = {'host':3,'spi':5,'i2c':6,'reload':1,'original':1,'envelope':1,
         'probe':1,'fault':1,'stop':1,'reset':1}
RATES = (98,99,100,101,102)
TESTS.update({str(rate):1 for rate in RATES})


NAMES = {
    "98": [
        "gate_profile.gate_profile"
    ],
    "99": [
        "gate_profile.gate_profile"
    ],
    "100": [
        "gate_profile.gate_profile"
    ],
    "101": [
        "gate_profile.gate_profile"
    ],
    "102": [
        "gate_profile.gate_profile"
    ],
    "envelope": [
        "bridge_tests.measured_envelope"
    ],
    "fault": [
        "bridge_tests.malformed_and_missing"
    ],
    "host": [
        "test.test_sequencer_pin_level",
        "test.reset_and_reselect",
        "uart_tx.host_loaded_uart_tx"
    ],
    "i2c": [
        "protocols.i2c_controller/name=fast/scenario=prompt",
        "protocols.i2c_controller/name=fast/scenario=stretch",
        "protocols.i2c_controller/name=fast/scenario=nack",
        "protocols.i2c_controller/name=std/scenario=prompt",
        "protocols.i2c_controller/name=std/scenario=stretch",
        "protocols.i2c_controller/name=std/scenario=nack"
    ],
    "original": [
        "bridge_tests.original_stop_reproduction"
    ],
    "probe": [
        "bridge_tests.sample_boundaries"
    ],
    "reload": [
        "reload.uart_to_read_rom"
    ],
    "reset": [
        "bridge_tests.reset_and_reload"
    ],
    "spi": [
        "protocols.uart_receiver",
        "protocols.spi_controller/mode=0",
        "protocols.spi_controller/mode=1",
        "protocols.spi_controller/mode=2",
        "protocols.spi_controller/mode=3"
    ],
    "stop": [
        "bridge_tests.stop_and_reload"
    ]
}


def check(root):
    if not __debug__:
        raise RuntimeError('Run without -O')
    reference = json.loads(Path(__file__).with_name('gate_rtl_hashes.json').read_text())
    inputs = None
    files = {}
    tests = []
    for group,expected in TESTS.items():
        path = root / ('gl-'+group)
        meta = json.loads((path/'inputs.json').read_text())
        assert meta['netlist_sha256'] == NETLIST and meta['archive_sha256'] == ARCHIVE
        if inputs is None:
            inputs = meta
        assert meta == inputs
        cases = list(ET.parse(path/'results.xml').iter('testcase'))
        # Cocotb includes filter-excluded cases as skipped in JUnit XML.
        # Every designated case must run and pass. A skipped required test fails.
        executed = []
        for case in cases:
            assert case.find('failure') is None and case.find('error') is None, (group,case.attrib)
            name = case.get('classname') + '.' + case.get('name')
            if case.find('skipped') is not None:
                assert name not in NAMES[group], (group,name,'required case skipped')
                continue
            executed.append(name)
            tests.append((group,name))
            print("GL_PASS",group,name)
        assert len(executed) == expected, (group,executed)
        assert sorted(executed) == sorted(NAMES[group]), (group,executed,NAMES[group])
        log = (path/'gate.log').read_text()
        assert f'TESTS={expected} PASS={expected} FAIL=0 SKIP=0' in log, group
        passed = re.findall(r'\*\*\s+(\S+)\s+PASS\s+[\d.]+\s+[\d.]+',log)
        assert sorted(passed) == sorted(NAMES[group]), (group,passed)
        for p in (path/'output').glob('*.json'):
            assert p.stem not in files
            files[p.stem] = p.read_bytes()
    assert len(tests) == 26 and len(set(name for group,name in tests)) == 22
    rows = []
    for rate in RATES:
        profile = json.loads(files.pop('profile_'+str(rate)))
        assert len(profile) == 16
        assert [r['case'] for r in profile] == [f'matrix_{rate}_{i}' for i in range(16)]
        assert {r['rate'] for r in profile} == {rate}
        rows.extend(profile)
    assert len(rows) == 80
    files['matrix'] = json.dumps(rows, sort_keys=True, separators=(',',':')).encode()
    (root/'matrix.json').write_bytes(files['matrix'])
    assert files.keys() == reference.keys(), files.keys() ^ reference.keys()
    for name,sha in reference.items():
        found = hashlib.sha256(files[name]).hexdigest()
        print("RTL_GL_COMPARE", name, found, "identical" if found == sha else "DIFF")
        assert found == sha, name
    print("GATE_VERIFIED 15 regressions + 6 directed bridge tests + 5 matrix profiles")
    print("26 passing executions, 22 distinct test names, 80 batches, 1280 exchanges")


if __name__ == '__main__':
    check(Path(sys.argv[1]))
