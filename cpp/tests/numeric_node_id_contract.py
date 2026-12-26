"""Actual-process check: a numeric node id in SPEEDTEST_NODES starts and is served as text."""
import argparse
import json
from pathlib import Path
import re

from http_contract import Server, request


def served(binary, nodes):
    server = Server(binary, {"SPEEDTEST_NODES": json.dumps(nodes)})
    try:
        listed = request(server.port, "GET", "/api/nodes")
        assert listed["status"] == 200
        page = request(server.port, "GET", "/")
        assert page["status"] == 200
        match = re.search(rb'<script[^>]*id="nodeConfig"[^>]*>(.*?)</script>', page["body"], re.S)
        assert match, "node configuration script missing"
        assert json.loads(match.group(1)) == listed["json"]["nodes"]
        return listed["json"]["nodes"]
    finally:
        server.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cpp", type=Path, required=True)
    args = p.parse_args()
    base = "https://node.example.invalid"
    numeric = served(args.cpp, [{"id": "local", "label": "Local", "base": ""},
                                {"id": 7, "label": "Seven", "base": base}])
    text = served(args.cpp, [{"id": "local", "label": "Local", "base": ""},
                             {"id": "7", "label": "Seven", "base": base}])
    # The page looks a node up by the text in its URL, so both forms must match.
    assert [node["id"] for node in numeric] == ["local", "7"]
    assert numeric == text
    print("PASS numeric node id starts and is served like its text form")


if __name__ == "__main__":
    main()
