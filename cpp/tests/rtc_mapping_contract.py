"""Actual C++ signaling and local UDP binding, with no STUN or public traffic."""

import argparse
import errno
import json
import socket
from pathlib import Path

from http_contract import Server, request

# A public-looking fixture is required by production config validation. The
# answer is only inspected, and the offer includes no ICE candidates, so
# neither endpoint can initiate ICE traffic to the fixture address.
MAPPED_IPV4 = "1.1.1.1"
OFFER = "\r\n".join((
    "v=0",
    "o=- 1234 1 IN IP4 127.0.0.1",
    "s=-",
    "t=0 0",
    "a=group:BUNDLE 0",
    "m=application 9 UDP/DTLS/SCTP webrtc-datachannel",
    "c=IN IP4 0.0.0.0",
    "a=ice-ufrag:map0",
    "a=ice-pwd:localMappingFixture123456",
    "a=ice-options:trickle",
    "a=fingerprint:sha-256 " + ":".join(["AB"] * 32),
    "a=setup:actpass",
    "a=mid:0",
    "a=sctp-port:5000",
    "",
))


def verify_loopback_binding(port):
    # A fresh exclusive socket must not be able to take the advertised
    # port on loopback while this peer is alive. Merely checking the SDP
    # address would also pass if ICE silently bound to a different NIC.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as error:
            if error.errno != errno.EADDRINUSE:
                raise
        else:
            raise AssertionError(f"ICE did not bind its advertised UDP port {port} on loopback")


def exercise(binary, mapped_ipv4=None):
    env = {
        "SPEEDTEST_RUST_RTC_EXPERIMENTAL": "1",
        "SPEEDTEST_RUST_ALLOW_PRIVATE_RTC_TEST": "1",
    }
    if mapped_ipv4:
        env["SPEEDTEST_WEBRTC_UDP4"] = mapped_ipv4
    server = Server(binary, env)
    attempt = "rtc-mapped-answer"
    headers = {"Content-Type": "application/json", "X-Speedtest-Attempt-Id": attempt}

    def signal(**body):
        return request(server.port, "POST", "/webrtc/offer",
                       json.dumps(dict(attemptId=attempt, **body)), headers)

    try:
        answer = signal(type="offer", sdp=OFFER)
        assert answer["status"] == 200, answer
        assert answer["json"]["type"] == "answer", answer
        candidates = [line.split() for line in answer["json"]["sdp"].splitlines()
                      if line.startswith("a=candidate:")]
        assert candidates, "ICE answer did not advertise a candidate"
        for candidate in candidates:
            assert candidate[1] == "1" and candidate[2].lower() == "udp", candidate
            assert candidate[4] == (mapped_ipv4 or "127.0.0.1"), candidate
            assert candidate[6:8] == ["typ", "host"], candidate
            port = int(candidate[5])
            assert 1 <= port <= 65535, candidate
            verify_loopback_binding(port)
        cancel = signal(action="cancel")
        assert cancel["status"] == 204, cancel
    finally:
        server.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    exercise(args.binary)
    exercise(args.binary, MAPPED_IPV4)
    print("WebRTC loopback and mapped ICE answers passed (no public traffic)")
