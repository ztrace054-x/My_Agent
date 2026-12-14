"""Optional offline interoperability gate. Requires an isolated MCP SDK environment."""
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep
from unittest.mock import patch

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.conversation import mcp_readonly as client
from app.conversation.providers import Control

HOST = "manuals.example.test"
PIN = "93.184.216.34"
URI = "urn:handbook:guide"


def exercise(directory, json_response):
    document = (ROOT / "docs/NEXUS.md").read_text(encoding="utf-8")
    peer = FastMCP("Handbook", stateless_http=True, json_response=json_response,
                   transport_security=TransportSecuritySettings(allowed_hosts=[HOST]))

    @peer.resource(URI, mime_type="text/markdown")
    def guide() -> str:
        return document

    @peer.resource("urn:handbook:other")
    def other() -> str:
        return "Outside the local allowlist"

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = listener.getsockname()
        server = uvicorn.Server(uvicorn.Config(
            peer.streamable_http_app(), log_level="warning", ssl_keyfile=str(directory / "key.pem"),
            ssl_certfile=str(directory / "cert.pem")))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def local_socket(control, target, timeout, source_address=None, *, address_allowed):
            # Only substitute the TCP destination. Keep SNI, TLS verification,
            # HTTP serialization, protocol checks and response parsing intact.
            if target != (PIN, 443) or not address_allowed(target):
                raise ValueError("Unexpected test destination")
            return socket.create_connection(address, timeout)

        try:
            for _ in range(100):
                if server.started:
                    break
                sleep(.05)
            else:
                raise RuntimeError("Local SDK server did not start")
            destination = client.Server("manual", "fixture", f"https://{HOST}/mcp", PIN, (URI,))
            with patch.object(Control, "connect", local_socket), patch.dict(
                    os.environ, SSL_CERT_FILE=str(directory / "cert.pem")):
                for action, uri in [("discover", None), ("read", URI)]:
                    approval = client.Approval(destination, "fixture", action, destination.snapshot, uri)
                    if not client.POLICY.authorize(action, "owner", destination.snapshot, approval).allowed:
                        raise RuntimeError("Fixture approval denied")
                    result = client.request(approval, Control(client.TIMEOUT))
                    if action == "discover":
                        if result["resources"] != [URI] or result["has_more"] or result["trusted"]:
                            raise RuntimeError("Unexpected listing")
                    elif result != dict(uri=URI, mime_type="text/markdown", text=document, trusted=False):
                        raise RuntimeError("Document mismatch")
        finally:
            server.should_exit = True
            thread.join(5)
            if thread.is_alive():
                raise RuntimeError("SDK shutdown timed out")
    print("PASS", "JSON" if json_response else "SSE", "filtered listing and exact document")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-subj", "/CN=" + HOST, "-addext", "subjectAltName=DNS:" + HOST,
                        "-keyout", "key.pem", "-out", "cert.pem"], cwd=temp,
                       stderr=subprocess.DEVNULL, check=True)
        for mode in (True, False):
            exercise(Path(temp), mode)
