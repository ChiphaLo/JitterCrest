"""Temporary measurement: single-stream upload over a shaped link, before and after."""
import base64, collections, hashlib, json, os, subprocess, sys, tempfile, time
from contextlib import contextmanager
from pathlib import Path
from playwright.sync_api import sync_playwright

before, after = sys.argv[1:3]
IP, EDGE, PORT = "10.99.0.2", 8444, 3010
root = Path(tempfile.mkdtemp())
sh = lambda *a, **k: subprocess.run([str(x) for x in a], check=True, **k)
sh("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=probe",
   "-addext", f"subjectAltName=IP:{IP}", "-keyout", root / "key.pem", "-out", root / "cert.pem", capture_output=True)
os.chmod(root / "key.pem", 0o644); os.chmod(root, 0o755)
pub = subprocess.check_output(["openssl", "x509", "-in", root / "cert.pem", "-pubkey", "-noout"])
der = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "der"], input=pub, check=True, capture_output=True).stdout
pin = base64.b64encode(hashlib.sha256(der).digest()).decode()


def link(mbit):
    for prefix, dev in (([], "vh"), (["ip", "netns", "exec", "srv"], "vs")):
        subprocess.run([*prefix, "tc", "qdisc", "del", "dev", dev, "root"], capture_output=True)
        if mbit:
            sh(*prefix, "tc", "qdisc", "add", "dev", dev, "root", "tbf", "rate", f"{mbit}mbit", "burst", "2mb", "latency", "20ms")


@contextmanager
def server(binary, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SPEEDTEST_", "ALLOWED_", "TRUST", "MAX_"))}
    env.update(PORT=str(PORT), SPEEDTEST_HOST="127.0.0.1", TRUST_PROXY_HEADERS="1", TRUSTED_PROXY_IPS="127.0.0.1",
               SPEEDTEST_TLS_PORT=str(EDGE), SPEEDTEST_TLS_HOST="0.0.0.0", SPEEDTEST_TLS_CERT=str(root / "cert.pem"),
               SPEEDTEST_TLS_KEY=str(root / "key.pem"), ALLOWED_ORIGINS=f"https://{IP}:{EDGE}", **extra)
    log = open(root / "log", "wb")
    p = subprocess.Popen(["ip", "netns", "exec", "srv", binary], env=env, stdout=log, stderr=log)
    try:
        for _ in range(100):
            if subprocess.run(["curl", "-sk", "-m", "2", "-o", os.devnull, "-f", f"https://{IP}:{EDGE}/health"]).returncode == 0: break
            time.sleep(.1)
        else: raise SystemExit("not ready " + (root / "log").read_text()[-2000:])
        yield
    finally:
        p.terminate(); p.wait()


def curl_round():
    """Native HTTP/2 client: one stream, 11 s."""
    c = subprocess.Popen(["curl", "-sk", "--http2", "-X", "POST", "-T", "-", "-H", "Expect:", "-m", "30", "-w", " http=%{http_code}",
                          f"https://{IP}:{EDGE}/upload-stream?warmupMs=1000"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=False)
    block, end = bytes(1 << 20), time.monotonic() + 11.1
    try:
        while time.monotonic() < end: c.stdin.write(block)
        c.stdin.close()
    except BrokenPipeError: pass
    c.stdin = None
    out = c.communicate()[0].decode()
    try:
        r = json.loads(out.rsplit(" http=", 1)[0])
        return f"{r['measuredBytes'] * 8 / r['measuredElapsedMs'] / 1e6:.2f} Gbit/s, {r['bytes'] / 2**30:.2f} GiB, http " + out.rsplit("=", 1)[1]
    except (ValueError, KeyError): return out[-160:]


JS = """async ([kind, streams]) => { document.querySelector('#speedThreads').value = String(streams);
 if (kind === 'full') { await run(); return ['download', 'upload'].map(k => k + ': ' + document.querySelector('#' + k).textContent + ' Mbps | ' + document.querySelector('#' + k + 'Meta').textContent).join(' || '); }
 try { const r = await runSpeedWorker(kind); return (r.stable / 1000).toFixed(2) + ' Gbit/s, ' + (r.totalBytes / 2 ** 30).toFixed(2) + ' GiB, complete=' + r.complete + ', window ' + r.ms.toFixed(0) + ' ms'; }
 catch (e) { return 'ERROR ' + document.querySelector('#' + kind + 'Meta').textContent; } }"""


def page_rounds(browser, kind, streams, rounds):
    page = browser.new_page()
    page.goto(f"https://{IP}:{EDGE}/?testMode=webrtc-contract")
    out = []
    for _ in range(rounds): out.append(page.evaluate(JS, [kind, streams]))
    page.close()
    return out


sh("ip", "netns", "add", "srv"); sh("ip", "link", "add", "vh", "type", "veth", "peer", "name", "vs")
sh("ip", "link", "set", "vs", "netns", "srv"); sh("ip", "addr", "add", "10.99.0.1/24", "dev", "vh"); sh("ip", "link", "set", "vh", "up")
for a in (["ip", "addr", "add", f"{IP}/24", "dev", "vs"], ["ip", "link", "set", "vs", "up"], ["ip", "link", "set", "lo", "up"]):
    sh("ip", "netns", "exec", "srv", *a)


def show(name, results):
    for i, r in enumerate(results, 1): print("RESULT", name, f"#{i}", r, flush=True)


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--no-sandbox", "--disable-gpu", "--ignore-certificate-errors-spki-list=" + pin])
    print("Chromium", browser.version)
    for mbit in (1500, 2000, 2500, 5000, 10000, 0):
        link(mbit)
        for label, binary in (("before", before), ("after", after)):
            name = f"{label} | link {mbit or 'unshaped'} Mbit/s |"
            for n in range(2):
                with server(binary): show(f"{name} curl h2 fresh server {n + 1}", [curl_round()])
            for n in range(3):
                with server(binary): show(f"{name} page 1 stream fresh server {n + 1}", page_rounds(browser, "upload", 1, 1))
    link(2500)
    for label, binary in (("before", before), ("after", after)):
        with server(binary): show(f"{label} | link 2500 | page 1 stream, 4 in a row", page_rounds(browser, "upload", 1, 4))
        with server(binary): show(f"{label} | link 2500 | page whole test, 2 in a row", page_rounds(browser, "full", 1, 2))
        with server(binary): show(f"{label} | link 2500 | page 4 streams, 2 in a row", page_rounds(browser, "upload", 4, 2))
    link(0)
    for label, binary in (("before", before), ("after", after)):
        with server(binary): show(f"{label} | unshaped | page 4 streams", page_rounds(browser, "upload", 4, 1))
        with server(binary): show(f"{label} | unshaped | page whole test", page_rounds(browser, "full", 1, 1))
    browser.close()
