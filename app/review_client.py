"""Send a local review request, confirming decisions on the terminal."""
import argparse
import json
import socket
import sys

from app.core.config import read_json
from app.security.audit import canonical
from app.review_service import LIMIT
from pathlib import Path


def call(path, request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect(path)
        connection.sendall(canonical(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            return json.loads(stream.readline(2 * LIMIT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    request = read_json(args.request)
    if request["action"] == "decide":
        preview = call(args.socket, {"action": "preview", "operation_id": request["operation_id"]})
        if preview["status"] != "pending" or not sys.stdin.isatty():
            return 2
        print(canonical(preview))
        answer = input("Type approve or reject to record your decision: ")
        if answer not in ("approve", "reject"):
            return 2
        request = {"action": "decide", "operation_id": request["operation_id"],
                   "binding": preview["binding"], "accepted": answer == "approve"}
    response = call(args.socket, request)
    print(canonical(response))
    return 2 if response["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
