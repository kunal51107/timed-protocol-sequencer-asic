"""Independent aggregation. A pass requires every job and each original RTL record."""
from pathlib import Path
import hashlib
import json
import sys
import xml.etree.ElementTree as ET

from gate_inputs import ARCHIVE, NETLIST

TESTS = {'host':3,'spi':5,'i2c':6,'reload':1,'original':1,'envelope':1,
         'probe':1,'fault':1,'stop':1,'reset':1}
RATES = (98,99,100,101,102)
TESTS.update({str(rate):1 for rate in RATES})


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
        assert len(cases) == expected, (group,len(cases))
        for case in cases:
            assert not any(case.find(k) is not None for k in ['skipped','failure','error'])
            name = case.get('classname') + '.' + case.get('name')
            tests.append((group,name))
            print("GL_PASS",group,name)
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
