"""Read-only search and article extracts from the public English Wikipedia API."""
from contextlib import closing
from functools import partial
import http.client
import ipaddress
import json
from urllib.parse import urlencode

from .providers import ProviderFailure

HOST = "en.wikipedia.org"
RESULTS = 2
MAX_BYTES = 32768
EXCERPT_CHARS = 1200


def public_address(endpoint):
    address = ipaddress.ip_address(endpoint[0])
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif address.scope_id is not None or address.sixtofour is not None or address.teredo is not None:
            return False
    if address.version == 6 and address.is_site_local:
        return False
    return address.is_global and not (address.is_multicast or address.is_reserved)


def _query(query, control):
    params = urlencode({
        "action": "query", "format": "json", "formatversion": 2,
        "generator": "search", "gsrsearch": query[:240], "gsrnamespace": 0,
        "gsrlimit": RESULTS, "gsrprop": "", "prop": "extracts",
        "exintro": 1, "explaintext": 1, "exchars": EXCERPT_CHARS, "exlimit": RESULTS,
    })
    control.check()
    connection = http.client.HTTPSConnection(HOST, 443, timeout=min(4, control.remaining()))
    with closing(connection) as conn:
        conn._create_connection = partial(control.connect, address_allowed=public_address)
        # Track the TLS socket before the handshake so Stop can interrupt it.
        http.client.HTTPConnection.connect(conn)
        conn.sock = conn._context.wrap_socket(conn.sock, server_hostname=HOST,
                                              do_handshake_on_connect=False)
        control.track(conn.sock)
        conn.sock.do_handshake()
        conn.request("GET", "/w/api.php?" + params, headers={
            "Accept": "application/json",
            "User-Agent": "SORA-DeepResearch/1.0 (https://github.com/ztrace054-x/My_Agent)",
        })
        with conn.getresponse() as response:
            if (response.status != 200 or response.headers.get_content_type() != "application/json"
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                return []
            body = response.read(MAX_BYTES + 1)
        control.check()
    if len(body) > MAX_BYTES:
        return []
    data = json.loads(body)
    return data["query"]["pages"]


def search(query, control):
    """Return bounded evidence rows. Network and format failures leave local evidence usable."""
    try:
        pages = _query(query, control)
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError,
            RecursionError, ProviderFailure):
        control.check()
        return []
    if not isinstance(pages, list):
        return []

    rows = []
    for page in pages[:RESULTS]:
        if not isinstance(page, dict) or page.get("ns") != 0:
            continue
        page_id = page.get("pageid")
        body = page.get("extract")
        if (type(page_id) is not int or not 0 < page_id < 2**63
                or not isinstance(body, str)):
            continue
        body = body[:EXCERPT_CHARS].encode("utf-8", errors="replace").decode().strip()
        if body:
            rows.append(dict(name="English Wikipedia", heading="", version="",
                             document=str(page_id), chunk_id="lead", body=body,
                             url=f"https://{HOST}/?curid={page_id}", web=True))
    return rows
