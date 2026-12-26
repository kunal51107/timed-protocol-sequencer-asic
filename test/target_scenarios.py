"""Deterministic black-box workloads. No device timing information is consulted."""
from random import Random

from target_peer import frame, PHASES, P, HALF, SEED

HALVES = [120, 60, 30, 24, 16, 12, 11, 10, 9, 8, 7, 6, 5]


def groups(name):
    if name.startswith("data"):
        part = int(name[-1])
        rng = Random(SEED+part)
        for n in range(64*part, 64*part+64, 8):
            # Two independent permutations across the four partitions.
            yield f"bytes_{n}", [
                frame(i, (157*i+43) & 255, high=12, low=12, gap=16,
                      phase=rng.choice(PHASES)) for i in range(n,n+8)], "pass"
        for k in range(2):
            batch = []
            for _ in range(8):
                phase = rng.randrange(2, P-1)
                if abs(phase-HALF) < 2:
                    phase += 4
                high = rng.choice([10,11,12,13,14])
                batch.append(frame(rng.randrange(256),rng.randrange(256),
                                   phase=phase, high=high, low=24-high,
                                   select=rng.randrange(16,23),tail=rng.randrange(8,18),
                                   gap=rng.randrange(18,34),lead=2,keep=6))
            yield f"random_{part}_{k}", batch, "pass"
    elif name in ("sweep","blocking"):
        for half in HALVES:
            batch = [frame(0x55,0xaa,phase=p, high=half,low=half) for p in PHASES]
            good = half >= (6 if name == "blocking" else 10)
            # Use independent runs below the boundary. A stuck blocking wait
            # could otherwise invalidate the initial state of subsequent trials.
            if not good:
                for j,f in enumerate(batch):
                    yield f"half_{half}_{j}", [f], "probe"
            else:
                yield f"half_{half}", batch, "pass"
        if name == "blocking":
            for cut in ("pre","h3","l4"):
                yield "stuck_"+cut, [frame(abort=cut)], "stuck"
            return
        for h,l in [(10,14),(14,10),(11,13),(12,18),(10.75,14.25)]:
            yield f"duty_{h}_{l}", [frame(0x55,0xaa,high=h,low=l,phase=p,keep=6,lead=2)
                                    for p in PHASES], "pass"
        for key, values in [("select",[10,11,12,13,16]), ("tail",[1,3,4,5,6,8]),
                            ("keep",[1,3,4,5,6,8]), ("gap",[2,3,4,6,12,16])]:
            for v in values:
                batch=[frame(0x55,0xaa,phase=HALF+1,**{key:v}) for _ in range(2 if key=="gap" else 1)]
                yield f"{key}_{v}", batch, "probe"
        for lead in (0.25,1,2,4):
            yield f"lead_{lead}", [frame(85,170,lead=lead,keep=6,phase=p) for p in (111,HALF+111)], "pass"
    elif name == "abort":
        for cut in ["pre"]+[s+str(i) for i in range(1,9) for s in "hl"]:
            for j, phase in enumerate([HALF-1,HALF+1]):
                batch = [frame(0x53,0xaa,abort=cut,phase=phase,gap=16),
                         frame(0xc9,0x3c,phase=phase)]
                yield f"abort_{cut}_{j}", batch, "recover"
        for cut in ("pre","h2","l3"):
            yield "stall_"+cut, [frame(abort=cut,stall=2048)], "recover"
        # Relative timing sweeps through all four poll residues.
        for cut in ("h3","l3","l8"):
            for i in range(0,9):
                yield f"close_{cut}_{i}", [frame(abort=cut,delta=i,phase=HALF+1)], "boundary"
        for i,delta in enumerate((-2/P,2/P)):
            # CS and the last SCK edge straddle a capture by one ps each.
            phase = HALF+1 if delta < 0 else HALF-1
            for cut in ("h3","l3","l8"):
                yield f"straddle_{cut}_{i}", [frame(abort=cut,delta=delta,phase=phase)], "boundary"
    elif name == "pair":
        for v in (0,3,4,5,6,7,8,12,36):
            yield f"pair_{v}", [frame([0x55,0x81],[0xaa,0xaa],extra=v,phase=p)
                                  for p in (HALF-1, HALF+1)], "pass" if v>=8 else "probe"
        for j in range(2):
            yield f"pair_stream_{j}", [
                frame([i,255-i],[0x5a,0xe7],extra=10,phase=PHASES[j*4+i]) for i in range(4)], "pass"
        # Exercise the longest cancellation path immediately after byte commit.
        yield "pair_rollover", [frame([85,170],[170,85],extra=10,abort="l8",phase=HALF+1,delta=5),
                                frame([1,2],[3,4],extra=10,phase=HALF+1)], "recover"
        for cut in ("h5","l8","h9","h15","l15"):
            yield f"pair_abort_{cut}", [frame([85,170],[170,85],extra=10,abort=cut,phase=HALF+1),
                                       frame([1,2],[3,4],extra=10,phase=HALF+1)], "recover"


def expected_rx(batch):
    data = bytearray()
    for f in batch:
        payload = bytes.fromhex(f["tx"])
        cut = f["abort"]
        if not cut:
            data.extend(payload)
        elif cut != "pre":
            full = (int(cut[1:]) - int(cut[0]=="h"))//8
            data.extend(payload[:full])
    return data.hex()


def mutations(source):
    def change(old, new):
        assert old in source
        return source.replace(old,new,1)
    common = frame(0x96,0xaa,lead=2,keep=6)
    yield "reversed", change("INL P1","INR P1"), common, "mosi"
    yield "first", change("LX 8","LX 8\n      OUTL P2"), common, "miso"
    yield "wrong_edge", change("INL P1","NOP").replace("DX send","INL P1\n      DX send"), common, "mosi"
    yield "late_update", change("send: OUTH P2","send: D 6\n      OUTH P2"), common, "setup"
    yield "no_cancel", change("rise: GET P3\n      JB cancel","rise: GET P3\n      NOP"), frame(abort="pre"), "release"
    yield "short_count", change("LX 8","LX 7"), common, "miso"
    yield "no_release", change("Z P2","NOP"), common, "release"
    yield "partial", change("cancel: Z P2","cancel: Z P2\n      PUSH"), frame(abort="h3"), "mosi"
