"""Compare two Release binaries on loopback; browser mode replays 100 ms chart samples."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from http_contract import Server, allocate_port

def replay(browser, url, samples):
    page = browser.new_page(viewport={"width":1280, "height":900}, device_scale_factor=2)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(url + "?testMode=webrtc-contract")
        page.wait_for_selector("#downloadSpeedChart canvas", state="attached", timeout=5000)
        page.locator("#downloadSpeedChart").scroll_into_view_if_needed()
        devtools = page.context.new_cdp_session(page)
        devtools.send("Performance.enable")
        metrics = lambda: {m["name"]: m["value"] for m in devtools.send("Performance.getMetrics")["metrics"]}
        before = metrics()
        result = page.evaluate("""async n => {
          const frames = () => speedCharts.download.view.frames;
          const baseline = frames();
          const beforePaint = speedCharts.download.view.paintMs;
          const canvas = document.querySelector('#downloadSpeedChart canvas');
          const ctx = canvas.getContext('2d');
          let strokes = 0, clearedPixels = 0;
          const stroke = ctx.stroke, clear = ctx.clearRect;
          ctx.stroke = function(...args) { strokes++; return stroke.apply(this, args); }
          ctx.clearRect = function(x, y, width, height) {
            clearedPixels += width * height;
            return clear.call(this, x, y, width, height);
          }
          startSpeedChart('download');
          const started = performance.now();
          for (let i = 1; i <= n; i++) {
            const atMs = i * 100;
            await new Promise(resolve => setTimeout(resolve, Math.max(0, started + atMs - performance.now())));
            const value = 460 + 55 * Math.sin(i/8) + 17 * Math.cos(i/3);
            addSpeedSample('download', {value, atMs, source:'fixture', referenceValue:460});
          }
          finishSpeedChart('download', {stable: 463.25, ms:n*100});
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
          const svg = document.querySelector('#downloadSpeedChart svg');
          const line = svg.querySelector('.speed-result-line');
          const v = speedCharts.download.view;
          return {samples:+svg.dataset.sampleCount, result:+line.dataset.resultMbps,
            provisional:line.dataset.provisional, frames:frames()-baseline, strokes, clearedPixels,
            wall_ms:performance.now()-started, paint_ms:v.paintMs-beforePaint, axis_builds:v.axisBuilds};
        }""", samples)
        after = metrics()
        assert not errors, errors
        assert result["samples"] == samples and result["result"] == 463.25 and result["provisional"] == "false", result
        result.update({k+"_ms": (after[k]-before[k])*1000
                       for k in ("TaskDuration", "ScriptDuration", "LayoutDuration")})
        return result
    finally:
        page.close()

def resources(process):
    proc = Path(f"/proc/{process.pid}")
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    status = (proc / "status").read_text().splitlines()
    return (sum(int(fields[i]) for i in (11, 12)) / os.sysconf("SC_CLK_TCK"),
            next(int(line.split()[1]) for line in status if line.startswith("VmHWM:")))


def transfer(url, mode, file, transfers, expected, client_cpus):
    command = ["curl", "--fail", "--silent", "--show-error", "--noproxy", "*",
               "--parallel", "--parallel-max", "4"]
    headers = ["--http2", "--insecure"] if mode == "h2-upload" else ["--http1.1"]
    # Keep response bodies separate so transfer metadata and receipt bytes
    # can be independently checked.
    with tempfile.TemporaryDirectory() as output:
        for i in range(transfers):
            if i:
                command.append("--next")
            command += headers + ["--fail", "--silent", "--show-error", "--noproxy", "*", "--max-time", "35"]
            command += ["--write-out", "%{json}\n", "--output", f"{output}/{i}" if mode.endswith("upload") else os.devnull]
            if mode.endswith("upload"):
                command += ["--request", "POST", "--upload-file", str(file), "--header", "Expect:"]
            command.append(url)
        if client_cpus:
            command = ["taskset", "-c", client_cpus] + command
        rows = [json.loads(line) for line in subprocess.check_output(command, text=True).splitlines()]
        assert len(rows) == transfers
        expected_proto = "2" if mode == "h2-upload" else "1.1"
        for row in rows:
            assert row["http_code"] == 200 and row["http_version"] == expected_proto, row
            assert row["size_upload" if mode.endswith("upload") else "size_download"] == expected, row
        if mode.endswith("upload"):
            for i in range(transfers):
                receipt = json.loads((Path(output) / str(i)).read_text())
                assert receipt["bytes"] == expected, receipt
                if mode == "h2-upload":
                    assert receipt["measuredBytes"] == expected, receipt


def server_run(binary, mode, temp, a):
    switches = {"SPEEDTEST_IO_THREADS": "2"}
    ssl_port = allocate_port()
    if mode == "h2-upload":
        switches.update(SPEEDTEST_TLS_HOST="127.0.0.1", SPEEDTEST_TLS_PORT=str(ssl_port),
                        SPEEDTEST_TLS_CERT=str(temp / "cert.pem"), SPEEDTEST_TLS_KEY=str(temp / "key.pem"),
                        TRUST_PROXY_HEADERS="1", TRUSTED_PROXY_IPS="127.0.0.1")
    server = Server(binary, switches)
    try:
        if a.server_cpus:
            cpus = {int(cpu) for cpu in a.server_cpus.split(",")}
            for tid in (Path("/proc") / str(server.process.pid) / "task").iterdir():
                os.sched_setaffinity(int(tid.name), cpus)
        if mode == "h2-upload":
            url = f"https://127.0.0.1:{ssl_port}/upload-stream?warmupMs=0"
        elif mode == "h1-upload":
            url = f"http://127.0.0.1:{server.port}/upload"
        else:
            url = f"http://127.0.0.1:{server.port}/download?size={a.mib << 20}"
        transfer(url, mode, temp / "payload", 1, a.mib << 20, a.client_cpus)
        before_cpu, _ = resources(server.process)
        start = perf_counter()
        transfer(url, mode, temp / "payload", a.transfers, a.mib << 20, a.client_cpus)
        wall = perf_counter() - start
        after_cpu, peak_rss = resources(server.process)
        total_mib = a.mib * a.transfers
        cpu = after_cpu - before_cpu
        return dict(total_mib=total_mib, seconds=wall, process_cpu_seconds=cpu,
                    cpu_seconds_per_gib=cpu*1024/total_mib,
                    mib_per_second=total_mib/wall, peak_rss_kib=peak_rss)
    finally:
        server.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chromium", help="Optional browser binary. If omitted, benchmark HTTP.")
    p.add_argument("--bin", action="append", type=Path, required=True,
                   help="Actual executable; supply baseline first, then candidate.")
    p.add_argument("--samples", type=int, default=100)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--mib", type=int, default=64)
    p.add_argument("--transfers", type=int, default=32)
    p.add_argument("--server-cpus", help="Comma-separated logical CPU IDs")
    p.add_argument("--client-cpus", help="CPU list accepted by taskset")
    p.add_argument("--case", choices=("h1-download", "h1-upload", "h2-upload"), action="append")
    a = p.parse_args()
    with ExitStack() as stack:
        if a.chromium:
            from playwright.sync_api import sync_playwright
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(executable_path=a.chromium, args=["--disable-gpu"])
            stack.callback(browser.close)
            servers = []
            for binary in a.bin:
                server = Server(binary, {})
                stack.callback(server.close)
                servers.append(server)
            jobs = [("chart", lambda i: replay(browser, f"http://127.0.0.1:{servers[i].port}/", a.samples))]
        else:
            if not (1 <= a.mib <= 64 and a.transfers >= 1 and a.mib * (a.transfers + 1) <= 4096):
                p.error("keep the fixed workload within the per-request and per-IP byte limits")
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            with (temp / "payload").open("wb") as f:
                f.truncate(a.mib << 20)
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=localhost", "-keyout", str(temp / "key.pem"),
                            "-out", str(temp / "cert.pem")], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            jobs = [(mode, lambda i, mode=mode: server_run(a.bin[i], mode, temp, a))
                    for mode in (a.case or ["h1-download", "h1-upload", "h2-upload"])]
        for name, job in jobs:
            for round_ in range(a.repeats):
                order = range(len(a.bin))
                if round_ % 2:
                    order = reversed(order)
                for i in order:
                    print(json.dumps(dict(case=name, round=round_+1, input=i, **job(i))), flush=True)


if __name__ == "__main__":
    main()
