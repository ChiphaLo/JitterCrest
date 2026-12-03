"""A/B the real served browser RTT helpers, independent of link timing and paint."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from http_contract import Server

WORKLOAD = """({size, repeats}) => {
  let seed = 24153;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  const samples = Array.from({length:size}, (_,seq) => ({
    seq, rtt: seq%371===0 ? 235+random()*80 : 26+random()*18
  }));
  let t = 0;
  const times = samples.map(() => (t += 4+random()*2));
  const analyze = (samples,times) => ({
    rtt:stats(samples), jitter:jitterMetrics(samples), brief:jitterBrief(samples),
    spikes:analyzeLagSpikes(samples,5), pacing:analyzePacing(times,5)
  });
  const encode = value => JSON.stringify(value, (_,v) => typeof v !== 'number' ? v
    : Object.is(v,-0) ? '-0' : Number.isFinite(v) ? v : String(v));
  const cases = [[], [0], [-0,0], [1,4,2,285], [Number.MAX_VALUE, -Number.MAX_VALUE],
    [0, null, undefined, Infinity, NaN, -5, 2, 2, -4], [1e16,1,-1e16,2],
    Array(8).fill(17)];
  const result = encode({
    workload:analyze(samples,times),
    checks: cases.map(values => {
      const rows = values.map((rtt,seq)=>({seq,rtt}));
      return {mixed:jitterMetrics(values), objects:analyze(rows,values)};
    })
  });
  for (let i=0; i<5; ++i) analyze(samples,times);
  let checksum = 0;
  const start = performance.now();
  for (let i=0; i<repeats; ++i) {
    const r = analyze(samples,times);
    checksum += r.rtt.p95 + r.jitter.mad + r.spikes.threshold + r.pacing.p95Interval;
  }
  return {elapsed_ms:performance.now()-start, checksum, result};
}"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True, type=Path)
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--chromium", required=True)
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--samples", type=int, default=12_000)
    p.add_argument("--iterations", type=int, default=30)
    a = p.parse_args()
    if not (1 <= a.rounds <= 20 and 2 <= a.samples <= 12_000 and 1 <= a.iterations <= 100):
        p.error("rounds, samples or iterations out of bounds")
    with sync_playwright() as pw, ExitStack() as stack:
        browser = pw.chromium.launch(executable_path=a.chromium, args=["--disable-gpu"])
        stack.callback(browser.close)
        pages = []
        for binary in (a.baseline, a.candidate):
            server = Server(binary, {})
            stack.callback(server.close)
            page = browser.new_page()
            stack.callback(page.close)
            page.goto(f"http://127.0.0.1:{server.port}/?testMode=webrtc-contract")
            page.wait_for_function("typeof analyzeLagSpikes === 'function' && !!window.__speedtestTestHooks")
            pages.append(page)
        expected = None
        for index in range(a.rounds):
            for which in ([0, 1] if index % 2 == 0 else [1, 0]):
                row = pages[which].evaluate(WORKLOAD, dict(size=a.samples, repeats=a.iterations))
                result = row.pop("result")
                if expected is None:
                    expected = result
                assert result == expected, "RTT statistics or stability decision differs from baseline"
                print(json.dumps(dict(case="rtt-analysis", input=which, round=index+1,
                                      samples=a.samples, iterations=a.iterations, **row)), flush=True)


if __name__ == "__main__":
    main()
