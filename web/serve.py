"""Serve only the packaged dashboard assets on loopback."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent / "dist"
ASSETS = {"index.html": "text/html", "style.css": "text/css", "app.js": "text/javascript", "mock.js": "text/javascript"}

class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        name = urlsplit(self.path).path[1:] or "index.html"
        if name not in ASSETS:
            self.send_error(404)
            return
        body = (ROOT / name).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ASSETS[name] + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    print("MY_AGENT dashboard at http://127.0.0.1:8000 · Ctrl+C to stop", flush=True)
    with ThreadingHTTPServer(("127.0.0.1", 8000), Dashboard) as server:
        server.serve_forever()
