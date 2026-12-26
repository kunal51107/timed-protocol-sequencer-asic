"""Cross-check new predictions against the saved Phase 1 and 2 evidence."""
from hashlib import sha256
import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from .timing import ROOT
from .timing_paths import listing
from .timing_trace import started

DIGESTS = {
    "RTL": "fdf0744da90fce7c74442fe011f40de683977a468f74caf7a579d4d9dcde59a7",
    "Gate": "ff406f7acaa84e8c538e1272daa6eb49578f0cd7fac37bcc5647e5cc9e79482c",
}


def require(ok, context):
    if not ok:
        raise ValueError(f"evidence mismatch {context}")


def replay(vcd, image, name):
    """Read the bridge_trace.py VCD dialect. No model PC or DUT internals as stimulus."""
    m = started(image)
    # Board.frame ends with eight deselected edges. The third accepts RUN.
    for _ in range(5):
        m.tick()
    values = {}
    edges = changes = 0
    ts = 0
    old = None

    def compare():
        nonlocal edges, changes, old
        if values["clk"]:
            m.tick(ui_in=values["ui_in"], uio_in=values["uio_in"])
            edges += 1
        actual = m.p_data, m.p_oe, m.uo_out
        observed = values["uio_out"], values["uio_oe"], values["uo_out"]
        require(actual == observed, (name, ts, actual, observed))
        if old is not None and old != observed:
            changes += 1
        old = observed

    # Capture inputs strictly before the edge. This recorder never moves
    # an input exactly on a rising edge. Compare settled outputs at that edge.
    rising = False
    for line in vcd.decode("ascii").splitlines():
        if line.startswith("#"):
            if rising or ts == 0 and values:
                compare()
            ts, rising = int(line[1:]), False
        elif line.startswith("b"):
            val, key = line[1:].split(" v")
            if key in ("ui_in", "uio_in"):
                require(not rising, (name, ts, "ambiguous input"))
            values[key] = int(val, 2)
        elif line.startswith(("0v", "1v")):
            key = line[2:]
            values[key] = int(line[0])
            if key == "clk":
                rising = bool(values[key])
            elif key == "rst_n":
                m.set_reset(bool(values[key]))
    if rising:
        compare()
    require(edges > 0, name)
    return dict(name=name, sha256=sha256(vcd).hexdigest(), edges=edges,
                changed_vectors=changes, mismatches=0)


def archives(directory):
    result = {}
    for kind, digest in DIGESTS.items():
        path = directory / ("Bridge_" + kind + "_Evidence.zip")
        require(sha256(path.read_bytes()).hexdigest() == digest, path)
        with ZipFile(path) as z:
            for line in z.read("SHA256SUMS").decode().splitlines():
                h, key = line.split("  ", 1)
                require(sha256(z.read(key)).hexdigest() == h, key)
            rows = []
            for key in sorted(z.namelist()):
                if key.startswith("pins/") and key.endswith(".vcd"):
                    name = Path(key).stem
                    stem = "bridge_fast" if name.startswith("original") else "bridge"
                    image, _ = listing((ROOT / "examples" / (stem+".asm")).read_text())
                    row = replay(z.read(key), image, name)
                    require(row["edges"] == json.loads(z.read(key[:-3]+"json"))["cycles"], key)
                    rows.append(row)
            require(len(rows) == 22, kind)
            result[kind] = dict(sha256=digest, waveforms=rows)
            for key in ("probe_results", "stop_envelope", "original_spans", "matrix"):
                data = json.loads(z.read(key+".json"))
                require(result.setdefault(key, data) == data, key)
    return result


def compare(directory):
    from .timing_study import metrics, simulate, study, translation

    data = archives(directory)
    results = study()
    for rate, expected in data.pop("original_spans").items():
        require(results[f"original_{rate}_0"]["spans"] == expected, rate)
    for case in data.pop("stop_envelope"):
        key = f"fixed_{case['rate']}_{case['extra']}"
        r = results[key]
        require(r["spans"] == case["spans"], key)
        require((r["pattern_verdict"] == "PASS") == case["accepted"], key)
        require(r["gaps"][0] == case["gap"], key)
    probe = data.pop("probe_results")
    offsets = results["fixed_100_0"]["offsets"]
    require(offsets["start qualification"] == probe["start_sample"], "qualifier")
    require([offsets[f"RX bit {i}"] for i in range(8)] == probe["data_samples"], "RX data")
    require(offsets["RX stop"] == probe["stop_sample"], "stop sample")
    for delay in range(3, 6):
        key = f"miso_extra_{delay}"
        require(results[key]["response"] == probe[key], key)
    checks = []
    for case in data.pop("matrix"):
        r = simulate(rate=case["rate"], idle=case["idle"], phase=case["phase"],
                     extra=case["delay"], requests=list(bytes.fromhex(case["tx"])),
                     responses=list(bytes.fromhex(case["reply"])))
        result = metrics(r)
        require(r["verdict"] == "PASS", (case["case"], result["failures"]))
        req, resp = translation(r)
        require((req, resp) == (case["tx"], "96" + case["reply"]), case["case"])
        selected = {}
        for k in ("high", "low", "cs_setup", "cs_hold", "gaps", "select_offsets"):
            selected[k] = result[k]
            require(result[k] == case["timing"][k], (case["case"], k, result[k], case["timing"][k]))
        checks.append(dict(case=case["case"], request=req, uart=resp, matched=selected))
    require(len(checks) == 80, "incomplete matrix")
    data.update(matrix_matches=checks, stop_cases=11, probe_results=probe,
                based_on="Phase 1 RTL and Phase 2 functional gates")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    results = compare(args.archives)
    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    for kind in DIGESTS:
        rows = results[kind]["waveforms"]
        print(kind, len(rows), "waveforms,", sum(r["edges"] for r in rows), "edges, no mismatch")
    print("80 batches, 11 stop cases and sampling probes matched")
