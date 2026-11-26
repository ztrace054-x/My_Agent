"""Send a local review request, confirming decisions on the terminal."""
import argparse
import json
import socket
import sys
from pathlib import Path

from app.core.config import read_json
from app.review_service import LIMIT
from app.security.audit import canonical
from app.security.reviewer_auth import peer_uid


def call(path, request, *, service_uid=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect(path)
        if service_uid is not None and peer_uid(connection) != service_uid:
            raise PermissionError("Unexpected review service UID")
        connection.sendall(canonical(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            return json.loads(stream.readline(2 * LIMIT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--service-uid", type=int, help="Expected service UID for kernel peer verification")
    parser.add_argument("request", type=Path)
    args = parser.parse_args()
    request = read_json(args.request)
    if request["action"] == "decide":
        preview = call(args.socket, {"action": "preview", "operation_id": request["operation_id"]}, service_uid=args.service_uid)
        if preview["status"] != "pending" or not sys.stdin.isatty():
            return 2
        print(canonical(preview))
        answer = input("Type approve or reject to record your decision: ")
        if answer not in ("approve", "reject"):
            return 2
        request = {"action": "decide", "operation_id": request["operation_id"],
                   "binding": preview["binding"], "accepted": answer == "approve"}
    response = call(args.socket, request, service_uid=args.service_uid)
    print(canonical(response))
    return 2 if response["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
