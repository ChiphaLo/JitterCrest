"""Temporary probe: how often does an oversized management request get its 413?"""
import collections, http.client, os, subprocess, sys, tempfile, time
from pathlib import Path
from http_contract import allocate_port, request

binary = sys.argv[1]
port, proxy_port = allocate_port(), allocate_port()
root = Path(tempfile.mkdtemp())
env = {k: v for k, v in os.environ.items() if not k.startswith(("SPEEDTEST_", "ALLOWED_", "TRUST"))}
env.update(PORT=str(port), SPEEDTEST_HOST="127.0.0.1", SPEEDTEST_ADMIN_TOKEN="probe-administrator-token-" + "0" * 32,
           SPEEDTEST_ADMIN_STATE=str(root / "state"), SPEEDTEST_PUBLIC_ORIGIN="https://localhost:1",
           ALLOWED_ORIGINS="https://localhost:1", RATE_MAX="1000", TRUST_PROXY_HEADERS="1", TRUSTED_PROXY_IPS="127.0.0.1")
server = subprocess.Popen([binary], env=env)
(root / "Caddyfile").write_text("{\n admin off\n auto_https off\n}\n"
    f"http://127.0.0.1:{proxy_port} {{\n bind 127.0.0.1\n reverse_proxy 127.0.0.1:{port}\n}}\n")
log = open(root / "caddy.log", "wb")
caddy = subprocess.Popen(["/usr/bin/caddy", "run", "--config", str(root / "Caddyfile"), "--adapter", "caddyfile"],
                         stdout=log, stderr=log, env=dict(os.environ, HOME=str(root)))
try:
    for p in (port, proxy_port):
        for _ in range(100):
            try:
                if request(p, "GET", "/health")["status"] == 200: break
            except OSError: pass
            time.sleep(.1)
    serial = iter(range(10**9))
    def once(p, size):
        n = next(serial)
        c = http.client.HTTPConnection("127.0.0.1", p, timeout=10)
        try:
            c.request("POST", "/api/enrollment/claim", b'{"padding":"' + b"x" * size + b'"}',
                      {"Content-Type": "application/json", "Origin": "https://localhost:1",
                       "X-Real-IP": f"198.18.{n // 250 % 250}.{n % 250 + 1}"})
            r = c.getresponse(); r.read()
            return str(r.status)
        except Exception as e:
            return type(e).__name__
        finally: c.close()
    for name, p in (("direct", port), ("caddy", proxy_port)):
        for size in (100, 17000, 200000, 3000000):
            print("PROBE", sys.argv[2], name, size, dict(collections.Counter(once(p, size) for _ in range(1000 if name == "direct" or size == 100 else 500 if size > 10**6 else 4000))), flush=True)
finally:
    caddy.terminate(); caddy.wait(); server.terminate(); server.wait()
    errors = collections.Counter(l.split('"msg":"')[-1].split('"')[0] for l in (root / "caddy.log").read_text().splitlines() if '"level":"error"' in l)
    print("CADDY", sum(errors.values()))
