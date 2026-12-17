"""Standard-library HTTP adapter around web.route(). Used by Vercel (api/index.py) and scripts/serve.py."""

from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from .web import MAX_BODY, route


class Handler(BaseHTTPRequestHandler):
    server_version = "KYCGuard"

    def _handle(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        length = int(self.headers.get("content-length") or 0)
        if length > MAX_BODY * 2:
            status, headers, body = 413, {"Content-Type": "application/json"}, b'{"error":"request too large"}'
        else:
            data = self.rfile.read(length) if length else b""
            ip = (self.headers.get("x-forwarded-for") or self.client_address[0]).split(",")[0].strip()
            status, headers, body = route(self.command, parts.path, query, data, ip,
                                          self.headers.get("content-type", ""))
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle

    def log_message(self, *args):          # keep request details out of stdout
        pass
