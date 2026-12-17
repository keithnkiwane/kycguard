import os
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kycguard.server import Handler  # noqa: E402


class handler(Handler):
    # Vercel rewrites every path to /api/index, so the function only sees "/api/index".
    # vercel.json passes the original path as __path; restore it before routing.
    def _handle(self):
        parts = urlsplit(self.path)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        orig = [v for k, v in pairs if k == "__path"]
        if orig:
            rest = urlencode([(k, v) for k, v in pairs if k != "__path"])
            self.path = (orig[0] or "/") + (("?" + rest) if rest else "")
        return super()._handle()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle
