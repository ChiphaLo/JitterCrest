"""Stability timeline in real Chromium: what it draws and what it costs.

Runs the page's own stability test over loopback WebRTC at 200 packets per
second for 60 seconds and records the chart's paint time, long tasks and frame
gaps. Then checks, on synthetic samples, that grouping packets never hides a
single slow one. Loopback says nothing about real networks, and headless
software rendering says nothing about phones or GPUs.
"""
import argparse
import json
import os
from pathlib import Path

from http_contract import Server
from playwright.sync_api import sync_playwright

RATE, SECONDS = 200, 60
PLANNED = RATE * SECONDS

WATCH = """() => {
  const watch = window.__chartWatch = { gaps: [], long: [], live: {} };
  new PerformanceObserver(list => list.getEntries().forEach(e => watch.long.push(e.duration)))
    .observe({ type: 'longtask' });
  let last = null;
  requestAnimationFrame(function tick(now) {
    if (document.getElementById('stabilityStatus').textContent.includes('Running')) {
      if (last !== null) watch.gaps.push(now - last);
      last = now;
      for (const id of ['stUpRttChart', 'stDownRttChart']) {
        const chart = window.__speedtestTestHooks.stabilityChart(id);
        if (chart) watch.live[id] = chart.stats;
      }
    }
    if (!watch.done) requestAnimationFrame(tick);
  });
}"""

SYNTHETIC = """({ planned, live }) => {
  const hooks = window.__speedtestTestHooks;
  let state = 7;
  const random = () => (state = state * 16807 % 2147483647) / 2147483647;
  const make = () => {
    const samples = [], missing = [];
    for (let seq = 0; seq < planned; seq += 1) {
      const t = seq / planned;
      let rtt = 38 + random() * 9;
      for (const [centre, height, width] of [[.3, 75, .008], [.62, 40, .02]])
        rtt += height * Math.exp(-(((t - centre) / width) ** 2)) * (.6 + .4 * random());
      if (random() < .0012) missing.push(seq); else samples.push({ seq, rtt });
    }
    return { samples, missing };
  };
  const up = make(), down = make();
  // One slow packet, alone among normal ones.
  up.samples.find(s => s.seq > planned * .85).rtt = 180;
  // And at least one lost packet, whatever the random numbers say.
  if (!up.missing.length) up.missing.push(up.samples.splice(Math.floor(planned * .5), 1)[0].seq);
  document.getElementById('stabilityResults').style.display = 'block';
  if (live) {
    const renderer = window.__live = hooks.createLiveStabilityRttRenderer(planned);
    up.samples.filter(s => s.seq < planned * .7).forEach(s => renderer.push('up', s));
    down.samples.filter(s => s.seq < planned * .7).forEach(s => renderer.push('down', s));
    return null;
  }
  const analysis = {};
  for (const [id, data] of [['stUpRttChart', up], ['stDownRttChart', down]]) {
    const spikes = analysis[id] = hooks.analyzeLagSpikes(data.samples, 5);
    hooks.drawStabilityRttChart(id, data.samples, spikes.baseline, spikes.threshold, planned,
      spikes.severeThreshold, { scaleMax: 200, missing: data.missing });
  }
  const chart = hooks.stabilityChart('stUpRttChart'), layout = chart.layout;
  const column = Math.floor(up.samples.find(s => s.rtt === 180).seq * layout.count / planned);
  const x = Math.floor((layout.edges[column] + layout.edges[column + 1]) / 2 * layout.dpr);
  const y = Math.round((layout.axisY - 170 / chart.scaleMax * layout.plotHeight) * layout.dpr);
  return {
    columns: layout.count,
    packets: layout.packets.reduce((a, b) => a + b, 0), samples: up.samples.length,
    peak: layout.peak[column],
    strip: Array.from(chart.ctx.getImageData(x - 1, y, 3, 1).data),
    // Reddest pixel at the foot of a column that lost a packet.
    loss: (() => {
      const i = Math.floor(up.missing[0] * layout.count / planned), left = Math.round(layout.edges[i] * layout.dpr);
      const data = chart.ctx.getImageData(left, Math.round((layout.axisY - 8) * layout.dpr),
        Math.round((layout.edges[i + 1] - layout.edges[i]) * layout.dpr), 1).data;
      let red = 0;
      for (let k = 0; k < data.length; k += 4) red = Math.max(red, data[k] - Math.max(data[k + 1], data[k + 2]));
      return red;
    })(),
    paintMs: chart.stats.paintMs,
  };
}"""


def percentile(values, p):
    return sorted(values)[int((len(values) - 1) * p)] if values else None


def real_run(page):
    page.select_option('#stabilityRate', str(RATE))
    page.select_option('#stabilityDuration', str(SECONDS))
    page.wait_for_function("() => !document.getElementById('runStability').disabled", timeout=30000)
    page.evaluate(WATCH)
    page.click('#runStability')
    page.wait_for_function(
        "() => /Complete|Incomplete|Error/.test(document.getElementById('stabilityStatus').textContent)",
        timeout=(SECONDS + 45) * 1000)
    page.evaluate("() => { window.__chartWatch.done = true; }")
    status = page.inner_text('#stabilityStatus')
    watch = page.evaluate("() => window.__chartWatch")
    assert set(watch['live']) == {'stUpRttChart', 'stDownRttChart'}, watch['live']
    result = dict(status=status, rate=RATE, seconds=SECONDS, planned=PLANNED,
                  received=page.evaluate("() => [window.__speedtestEvidence.stability.upload.received, window.__speedtestEvidence.stability.download.received]"),
                  frames=len(watch['gaps']), frame_gap_ms_p50=percentile(watch['gaps'], .5),
                  frame_gap_ms_p99=percentile(watch['gaps'], .99), frame_gap_ms_max=max(watch['gaps'] or [0]),
                  long_tasks=len(watch['long']), long_task_ms_max=max(watch['long'] or [0]), charts=watch['live'])
    print(json.dumps(result, indent=2), flush=True)
    if os.environ.get('GITHUB_ACTIONS'):
        # Shown on the run's page, so the numbers can be read without the report.
        print('::notice title=Stability chart, 200 packets per second::' + json.dumps(result), flush=True)
    assert status.endswith('Complete'), result
    for chart in watch['live'].values():
        assert chart['frames'] > 0, result
        # A full minute of painting must stay well below one percent of it.
        assert chart['paintMs'] < SECONDS * 1000 * .01, result
        assert chart['maxPaintMs'] < 16.7, result
    return result


def drawing(browser, url, screenshots):
    results = {}
    for name, planned, live, width, scheme in [
            ('final-200pps-60s', PLANNED, False, 1280, 'light'), ('final-200pps-60s-dark', PLANNED, False, 1280, 'dark'),
            ('final-200pps-60s-phone', PLANNED, False, 390, 'light'), ('live-200pps-60s', PLANNED, True, 1280, 'light'),
            ('final-20pps-10s', 200, False, 1280, 'light')]:
        page = browser.new_page(viewport=dict(width=width, height=900), device_scale_factor=2, color_scheme=scheme)
        try:
            page.goto(url)
            value = page.evaluate(SYNTHETIC, dict(planned=planned, live=live))
            page.wait_for_timeout(900)
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), name
            heights = page.evaluate("""() => ['stUpRttChart','stDownRttChart'].map(id =>
              window.__speedtestTestHooks.stabilityChart(id).layout.plotHeight)""")
            assert heights[0] == heights[1], (name, heights)
            if value:
                assert value['packets'] == value['samples'] and value['peak'] == 180, (name, value)
                # The lone 180 ms packet reaches above 170 ms: ink, not background.
                assert max(value['strip'][3::4]) > 100, (name, value)
                assert value['loss'] > 100, (name, value)
                # A resize regroups the same packets instead of losing any.
                page.set_viewport_size(dict(width=width - 60, height=900))
                page.wait_for_timeout(300)
                assert page.evaluate("""() => { const c = window.__speedtestTestHooks.stabilityChart('stUpRttChart');
                  return [c.layout.packets.reduce((a, b) => a + b, 0), Math.abs(c.layout.width - c.canvas.clientWidth) < 1,
                          c.needsFullRedraw]; }""") == [value['samples'], True, False], name
                page.set_viewport_size(dict(width=width, height=900))
                page.wait_for_timeout(300)
            if screenshots:
                page.locator('#stabilityPanel').screenshot(path=str(screenshots / f'{name}.png'))
            results[name] = value or dict(live=True)
        finally:
            page.close()
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cpp', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--screenshots', type=Path)
    a = p.parse_args()
    if a.screenshots:
        a.screenshots.mkdir(parents=True, exist_ok=True)
    report = dict(passed=False, purpose='stability_timeline_rendering')
    server = Server(a.cpp, {'SPEEDTEST_RUST_RTC_EXPERIMENTAL': '1', 'SPEEDTEST_RUST_ALLOW_PRIVATE_RTC_TEST': '1'}, allow_self=True)
    url = f'http://127.0.0.1:{server.port}/?testMode=local'
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=['--disable-gpu', '--disable-features=WebRtcHideLocalIpsWithMdns'])
            try:
                report['chromium'] = browser.version
                report['drawing'] = drawing(browser, url, a.screenshots)
                page = browser.new_page(viewport=dict(width=1280, height=900), device_scale_factor=2)
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.goto(url)
                report['real_run'] = real_run(page)
                assert not errors, errors
            finally:
                browser.close()
        report['passed'] = True
    except BaseException as e:
        report.update(error_type=type(e).__name__, error=str(e))
        raise
    finally:
        server.close()
        a.output.write_text(json.dumps(report, indent=2) + '\n')
    print('stability chart contract passed', flush=True)


if __name__ == '__main__':
    main()
