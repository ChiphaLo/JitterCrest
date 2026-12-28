"""Temporary probe: what a client gets when the server refuses an upload part-way."""
import base64, collections, hashlib, json, os, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from http_contract import allocate_port, request

binary, label, mode = sys.argv[1:4]
root = Path(tempfile.mkdtemp())
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-keyout", root / "key.pem", "-out", root / "cert.pem"],
               check=True, capture_output=True)
MIB = 1 << 20
bodies = {}
for size in (int(1.2 * MIB), 4 * MIB, 8 * MIB):
    bodies[size] = root / f"body-{size}"; bodies[size].write_bytes(bytes(size))


@contextmanager
def stack(**extra):
    port, edge, h1, h2 = [allocate_port() for _ in range(4)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPEEDTEST_", "ALLOWED_", "TRUST", "MAX_"))}
    env.update(PORT=str(port), SPEEDTEST_HOST="127.0.0.1", RATE_MAX="1000", SPEED_RATE_MAX="2000",
               TRUST_PROXY_HEADERS="1", TRUSTED_PROXY_IPS="127.0.0.1",
               SPEEDTEST_TLS_PORT=str(edge), SPEEDTEST_TLS_HOST="127.0.0.1",
               SPEEDTEST_TLS_CERT=str(root / "cert.pem"), SPEEDTEST_TLS_KEY=str(root / "key.pem"),
               ALLOWED_ORIGINS=f"https://localhost:{edge},https://localhost:{h2}", **extra)
    proxy = f"reverse_proxy 127.0.0.1:{port} {{\n header_up X-Real-IP {{http.request.remote.host}}\n header_up X-Forwarded-For {{http.request.remote.host}}\n flush_interval -1\n }}"
    (root / "Caddyfile").write_text("{\n admin off\n auto_https off\n}\n"
        f"http://127.0.0.1:{h1} {{\n bind 127.0.0.1\n {proxy}\n}}\n"
        f"https://localhost:{h2}, https://127.0.0.1:{h2} {{\n bind 127.0.0.1\n tls {root}/cert.pem {root}/key.pem\n {proxy}\n}}\n")
    log = open(root / "log", "wb")
    procs = [subprocess.Popen([binary], env=env, stdout=log, stderr=log),
             subprocess.Popen(["/usr/bin/caddy", "run", "--config", root / "Caddyfile", "--adapter", "caddyfile"],
                              stdout=log, stderr=log, env=dict(os.environ, HOME=str(root)))]
    try:
        for p in (port, h1):
            for _ in range(100):
                try:
                    if request(p, "GET", "/health")["status"] == 200: break
                except OSError: pass
                time.sleep(.1)
            else: raise SystemExit("not ready: " + (root / "log").read_text()[-2000:])
        yield {"direct": f"http://127.0.0.1:{port}", "caddy-h1": f"http://127.0.0.1:{h1}",
               "caddy-h2": f"https://127.0.0.1:{h2}", "edge-h2": f"https://127.0.0.1:{edge}"}, edge, h2
    finally:
        for p in procs: p.terminate()
        for p in procs: p.wait()


def raw():
    serial = iter(range(10**9))
    big = str(32 << 30)
    for name, path, size, extra in [
        ("upload just over limit (1.2 MiB, limit 1)", "/upload", int(1.2 * MIB), dict(MAX_UPLOAD=str(MIB), UPLOAD_BYTE_BUDGET_PER_IP=big)),
        ("upload far over limit (8 MiB, limit 1)", "/upload", 8 * MIB, dict(MAX_UPLOAD=str(MIB), UPLOAD_BYTE_BUDGET_PER_IP=big)),
        ("upload-stream over limit (8 MiB, limit 1)", "/upload-stream", 8 * MIB, dict(MAX_UPLOAD=str(MIB), MAX_STREAM_UPLOAD=str(MIB), UPLOAD_BYTE_BUDGET_PER_IP=big)),
        ("upload over byte budget (4 MiB, budget 1)", "/upload", 4 * MIB, dict(UPLOAD_BYTE_BUDGET_PER_IP=str(MIB))),
    ]:
        with stack(**extra) as (urls, _, _):
            for route, base in urls.items():
                def once(_):
                    n = next(serial)
                    r = subprocess.run(["curl", "-sk", "-o", os.devnull, "-w", "%{http_code} exit=%{exitcode}", "-m", "15",
                                        "--interface", f"127.0.{n // 250 % 250 + 1}.{n % 250 + 1}", "-H", "Expect:",
                                        "-H", "Content-Type: application/octet-stream",
                                        "--data-binary", f"@{bodies[size]}", base + path], capture_output=True, text=True)
                    return r.stdout
                with ThreadPoolExecutor(4) as pool:
                    got = collections.Counter(pool.map(once, range(500)))
                print("PROBE", label, "|", name, "|", route, "|", dict(got.most_common()), flush=True)


def page():
    pub = subprocess.check_output(["openssl", "x509", "-in", root / "cert.pem", "-pubkey", "-noout"])
    der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "der"], input=pub, check=True, capture_output=True).stdout
    pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
    from playwright.sync_api import sync_playwright
    cases = [("stream limit 64 MiB", dict(MAX_STREAM_UPLOAD=str(64 * MIB), UPLOAD_BYTE_BUDGET_PER_IP=str(32 << 30)), 10, (1, 4)),
             ("byte budget 64 MiB", dict(UPLOAD_BYTE_BUDGET_PER_IP=str(64 * MIB)), 10, (1, 4)),
             ("default limits", {}, 2, (1,))]
    for name, extra, rounds, threads in cases:
        with stack(**extra) as (_, edge, h2), sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--disable-gpu", "--ignore-certificate-errors-spki-list=" + pin])
            for route, port in (("edge-h2", edge), ("caddy-h2", h2)):
                for streams in threads:
                    shown, statuses = collections.Counter(), collections.Counter()
                    for _ in range(rounds):
                        page = browser.new_page()
                        page.on("response", lambda r: "/upload-stream" in r.url and statuses.update([r.status]))
                        for attempt in range(5):
                            try:
                                page.goto(f"https://localhost:{port}/?testMode=webrtc-contract"); break
                            except Exception as e:
                                print("GOTO", route, str(e).splitlines()[0], flush=True); time.sleep(1)
                        shown.update([page.evaluate("""async n => { document.querySelector('#speedThreads').value=String(n);
                          try { const r=await runSpeedWorker('upload'); return 'result '+(r.stable>1562?'over':'under')+' 1.56 Gbit/s, '+(r.totalBytes>2**31?'over':'under')+' 2 GiB'; }
                          catch(e) { return 'error shown: '+document.querySelector('#uploadMeta').textContent; } }""", streams)])
                        page.close()
                    print("PAGE", label, "|", name, "|", route, "| streams", streams, "|", dict(shown), "| http", dict(statuses), flush=True)
            browser.close()


raw() if mode == "raw" else page()
