"""Verify the offline lessons against the original recital's two-hand export.

Run test_piano_seat_track.gd in the clean private kit first, with PIANO_OUT
set to an empty local directory. Only the 42 score joints are read here.
Pass the export, original bells.json and piano.json instrument map, in order.
No creator body, texture, saved player or sample library is an input.
"""
import base64
import hashlib
import json
from math import ceil, isfinite
from pathlib import Path
import re
import struct
import sys


def verify(samples, score, keyboard):
    page = (Path(__file__).resolve().parents[1] / "piano-practice/index.html").read_text(encoding="utf-8")
    code = re.search(r"<script>(.*?)</script>", page, re.S)[1]
    digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    assert "script-src 'sha256-" + digest + "'" in page
    packed = base64.b64decode(re.search(r'const poses=Uint8Array.from\(atob\("([^"]+)"', code)[1], validate=True)
    assert len(samples) == 3001 * 42 * 3 * 4 and len(packed) == len(samples)//2
    for i, ((raw,), (stored,)) in enumerate(zip(struct.iter_unpack("<f", samples), struct.iter_unpack("<h", packed))):
        value = raw - (0.81 if i % 3 == 1 else 0.0)
        assert isfinite(raw) and abs(stored / 50000.0 - value) < 0.0000101, i
    events = [[n["tick"] / 768, n["end"] / 768, n["pitch"], n["part"], n["finger"]]
              for n in score["notes"] if n["part"] in ("L", "R")]
    assert len(events) == 76 and events == json.loads(re.search(r"const notes=(.*?);", code)[1])
    worst = 0
    for start, end, pitch, side, digit in events:
        target = keyboard["sockets"]["key_" + str(pitch)]["position_m"][0]
        for tick in range(ceil(start*120), ceil(end*120)):
            i = (tick * 42 + (21 if side == "R" else 0) + digit * 4) * 12
            worst = max(worst, abs(struct.unpack_from("<f", samples, i)[0] - target))
    assert worst <= 0.000002, worst
    print("76 attacks, 3001 samples, 42 joints, peak raw key-centre error (m)", worst)


if __name__ == "__main__":
    raw, notes, mapping = map(Path, sys.argv[1:])
    verify(raw.read_bytes(), json.loads(notes.read_bytes()), json.loads(mapping.read_bytes()))
