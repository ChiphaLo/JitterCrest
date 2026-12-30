"""Actual-process check: a fast single-stream speed test fits the default limits.

The page streams one body for 11 seconds (1 s warm-up, 10 s window) in each
direction, so the size of a test grows with the link. This moves as many bytes as
a 2.5 Gbit/s link would, twice within one budget window, as a user repeating the
test does.
"""
import argparse
import json
from pathlib import Path
import select
import socket
import time

from http_contract import Server, raw_response, request

ROUND = 2_500_000_000 // 8 * 11
BLOCK = b"x" * (1 << 20)


def upload(port, size):
    """One chunked body, as the built-in TLS listener relays a browser stream."""
    with socket.create_connection(("127.0.0.1", port), timeout=30) as s:
        s.sendall(b"POST /upload-stream?warmupMs=1000 HTTP/1.1\r\nHost: localhost\r\n"
                  b"Transfer-Encoding: chunked\r\n\r\n")
        frame = b"%x\r\n%s\r\n" % (len(BLOCK), BLOCK)
        try:
            for _ in range(size // len(BLOCK)):
                if select.select([s], [], [], 0)[0]:
                    break  # refused part-way
                s.sendall(frame)
            else:
                rest = size % len(BLOCK)
                s.sendall(b"%x\r\n%s\r\n0\r\n\r\n" % (rest, BLOCK[:rest]))
        except (BrokenPipeError, ConnectionResetError):
            pass  # the response says why
        reply = raw_response(s.makefile("rb"))
        assert reply, "no response"
        return reply["status"], json.loads(reply["body"])


def download(port, size):
    """Read one stream up to size, then leave as the page does; returns the bytes received."""
    with socket.create_connection(("127.0.0.1", port), timeout=30) as s:
        s.sendall(b"GET /download-stream?maxMs=20000 HTTP/1.1\r\nHost: localhost\r\n\r\n")
        head = s.recv(12, socket.MSG_WAITALL)
        assert head == b"HTTP/1.1 200", head
        buffer, received = bytearray(len(BLOCK)), 0
        while received < size:
            try:
                count = s.recv_into(buffer)
            except ConnectionResetError:
                break
            if not count:
                break  # refused part-way
            received += count
        return received


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cpp", type=Path, required=True)
    args = p.parse_args()
    assert ROUND % len(BLOCK), "the last chunk must not be empty"
    server = Server(args.cpp, {})
    try:
        for attempt in (1, 2):
            started = time.monotonic()
            received = download(server.port, ROUND)
            assert received >= ROUND, (attempt, "download ended early", received)
            status, body = upload(server.port, ROUND)
            assert status == 200 and body["bytes"] == ROUND, (attempt, status, body)
            print(f"PASS test {attempt}: {ROUND} bytes each way in {time.monotonic() - started:.1f} s", flush=True)
        assert request(server.port, "GET", "/health")["status"] == 200
    finally:
        server.close()
    # An operator's own lower budget still applies.
    server = Server(args.cpp, {"DOWNLOAD_BYTE_BUDGET_PER_IP": str(4 << 30), "UPLOAD_BYTE_BUDGET_PER_IP": str(4 << 30)})
    try:
        statuses = [upload(server.port, ROUND)[0] for _ in range(2)]
        assert statuses == [200, 429], statuses
        received = [download(server.port, ROUND) >= ROUND for _ in range(2)]
        assert received == [True, False], received
    finally:
        server.close()
    print("PASS configured per-client budgets still refuse the excess")


if __name__ == "__main__":
    main()
