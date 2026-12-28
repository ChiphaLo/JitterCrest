"""Actual-process check: rejecting a management request early must not reset the connection.

A reverse proxy may still be sending the body when the 413 arrives. Closing with
unread data resets the connection, and the proxy then reports 502 instead.
"""
import argparse
import os
from pathlib import Path
import socket
import tempfile
import time

from http_contract import Server, raw_response, request

CLAIM = b"POST /api/enrollment/claim HTTP/1.1\r\nHost: localhost\r\n"


def rejected(stream):
    reply = raw_response(stream)
    assert reply and reply["status"] == 413 and reply["headers"]["connection"] == "close", reply


def late_body(port, size):
    """The rest of the body arrives after the server has already answered."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(CLAIM + f"Content-Length: {size}\r\n\r\n".encode() + b"x" * 4000)
        time.sleep(.2)
        for _ in range(2):
            s.sendall(b"x" * ((size - 4000) // 2))
            time.sleep(.1)
        stream = s.makefile("rb")
        rejected(stream)
        assert stream.read(1) == b""


def unfinished_body(port):
    """A client that never finishes its body cannot hold the connection open."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(CLAIM + b"Content-Length: 17000\r\n\r\nx")
        started = time.monotonic()
        stream = s.makefile("rb")
        rejected(stream)
        while time.monotonic() - started < 4:
            try:
                s.sendall(b"x")
            except (BrokenPipeError, ConnectionResetError):
                return
            time.sleep(.1)
        raise AssertionError("connection still open after the response")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cpp", type=Path, required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="jc-early-") as state:
        server = Server(args.cpp, {"SPEEDTEST_ADMIN_TOKEN": "early-response-token-" + os.urandom(16).hex(),
                                   "SPEEDTEST_ADMIN_STATE": state,
                                   "SPEEDTEST_PUBLIC_ORIGIN": "https://localhost:1",
                                   "ALLOWED_ORIGINS": "https://localhost:1"})
        try:
            for size in (17000, 200000, 3000000):
                late_body(server.port, size)
            unfinished_body(server.port)
            assert request(server.port, "GET", "/health")["status"] == 200
        finally:
            server.close()
    print("PASS early management rejections reach a client that is still sending")


if __name__ == "__main__":
    main()
