"""Extract only the attested submission netlist, and record exact model bytes."""
from pathlib import Path
import hashlib
import json
import os
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HW = '2b169e4fb058bd88ccdadcb5127c4680b398fb50'
BRIDGE = '55da41892292dadbfc8542dfb6b1605050d02bd2'
RUN = 51404096091
ARTIFACT = 17701890987
ARCHIVE = '878e2d984febcc7ea196e3dab02ee7e13c9dc450f80ff8c0c7a125d275c9d01a'
NETLIST = '28417b998490ab32624f5d50b31cd42b0f51b9205b29778d04f0e3fea99d6dc5'
GDS = 'aade2c16ef5a1be5621136aa6ad35b1b2f0afc36cb9d72303732ad96966f803e'
TOP = 'tt_um_kunal_timed_protocol_sequencer'
PDK = 'ihp-sg13cmos5l'
VERSION = 'e73adb4045731ddec21634146d536380057f6a26'
REPO = 'kunal51107/timed-protocol-sequencer-asic'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare(archive, pdk_root):
    if not __debug__:
        raise RuntimeError('Run with checks enabled')
    assert digest(archive.read_bytes()) == ARCHIVE, 'wrong submission archive'
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        src = json.loads(z.read("tt_submission/commit_id.json"))
        pdk = json.loads(z.read("tt_submission/pdk.json"))
        assert src['commit'] == HW
        assert src['workflow_url'] == f'https://github.com/{REPO}/actions/runs/{RUN}'
        assert pdk['PDK'] == PDK and pdk['PDK_VERSION'] == VERSION
        for name in ('project.v','sequencer_engine.v','sequencer_fifo.v'):
            path = 'src/' + name
            assert z.read(path) == (ROOT/path).read_bytes(), path
        nl = z.read(f'tt_submission/{TOP}.v')
        assert digest(nl) == NETLIST
        assert digest(z.read(f'tt_submission/{TOP}.gds')) == GDS
    models = {}
    for lib, name in [('io','io'), ('stdcell','udp'), ('stdcell','stdcell')]:
        rel = f'{PDK}/libs.ref/sg13cmos5l_{lib}/verilog/sg13cmos5l_{name}.v'
        models[rel] = digest((pdk_root / rel).read_bytes())
    out = ROOT/'test/gate_level_netlist.v'
    out.write_bytes(nl)
    assert digest(out.read_bytes()) == NETLIST
    record = dict(source=src, pdk=pdk, bridge=BRIDGE, artifact=ARTIFACT,
                  archive_sha256=ARCHIVE, netlist_sha256=NETLIST, gds_sha256=GDS,
                  netlist_bytes=len(nl), models=models,
                  firmware_source_sha256=digest((ROOT/'examples/bridge.asm').read_bytes()))
    print('GATE_INPUTS', json.dumps(record, sort_keys=True))
    (ROOT/'test/inputs.json').write_text(json.dumps(record, sort_keys=True, indent=2)+'\n')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(os.environ['PDK_ROOT']))
