"""Single-user review, bound only to localhost, with no access log."""
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def make_server(board, *, review=False):
    prefix = "/" + secrets.token_urlsafe(24) + "/"
    page = Path(__file__).with_name("review.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, data, code=200):
            html = isinstance(data, bytes)
            payload = data if html else json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def allowed(self):
            host = f"127.0.0.1:{self.server.server_port}"
            return (self.headers.get("Host") == host and
                    self.headers.get("Origin", "http://" + host) == "http://" + host)

        def do_GET(self):
            parts = urlsplit(self.path)
            if self.allowed():
                if parts.path == prefix:
                    return self.respond(page)
                if parts.path == prefix + "data":
                    data = board.data()
                    if not review:
                        del data["cases"]
                    return self.respond(data)
                if review and parts.path == prefix + "case":
                    key = parse_qs(parts.query).get("id", [""])[0]
                    if key in board.cases:
                        return self.respond(board.detail(key))
            self.respond({}, 404)

        def do_POST(self):
            if (not review or self.path != prefix + "review" or not self.allowed()
                    or self.headers.get_content_type() != "application/json"):
                return self.respond({}, 403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024:
                    raise ValueError
                doc = json.loads(self.rfile.read(length))
                board.review(doc["id"], doc["verdict"])
            except (KeyError, TypeError, ValueError):
                return self.respond({}, 400)
            self.respond({"ok": True})

    server = HTTPServer(("127.0.0.1", 0), Handler)
    return server, f"http://127.0.0.1:{server.server_port}{prefix}"
