"""Run alternating C++ RTC-statistics benchmarks with matching input and checksums."""
import argparse
import json
from pathlib import Path
import random
import subprocess

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True, type=Path)
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--rounds", type=int, default=7)
    p.add_argument("--samples", type=int, default=12_000)
    a = p.parse_args()
    if not (1 <= a.rounds <= 20 and 2 <= a.samples <= 12_000):
        p.error("rounds or samples out of bounds")
    rng = random.Random(260303)
    t = 0
    times = []
    for _ in range(a.samples):
        t += rng.uniform(4, 6)
        times.append(t)
    delays = [rng.triangular(0, 20, 1) for _ in times]
    commands = [[str(binary.resolve())] for binary in (a.baseline, a.candidate)]
    for operation, iterations in (("rtc-summary", 100), ("percentile", 400)):
        payload = json.dumps(dict(operation=operation, iterations=iterations,
                                  times=times, delays=delays, values=delays))
        expected = None
        for index in range(a.rounds):
            for which in ([0, 1] if index % 2 == 0 else [1, 0]):
                row = json.loads(subprocess.check_output(commands[which], input=payload, text=True))
                pair = row["checksum"], row["warmup_checksum"]
                if expected is None:
                    expected = pair
                assert pair == expected, (operation, which, row, expected)
                print(json.dumps(dict(case=operation, input=which, round=index+1,
                                      samples=a.samples, **row)), flush=True)

if __name__ == "__main__":
    main()
