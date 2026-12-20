"""
KMC web server — tiny static file server with HTTP reverse proxy.

Serves the vanilla JS frontend and proxies /api/* to core-api.
WebSocket connections go directly from the browser to core-api:8000
(CORS is configured on core-api for localhost:8080).

Uses only Python stdlib. No framework.

Env vars:
  PORT         — listen port (default: 80)
  CORE_API_URL — core-api base URL (default: http://core-api:8000)
"""

import http.server
import os
import urllib.request
import urllib.error
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("web")

PORT = int(os.getenv("PORT", "80"))
CORE_API_URL = os.getenv("CORE_API_URL", "http://core-api:8000")
STATIC_DIR = os.path.dirname(os.path.abspath(__file__))


class KMCRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serves static files and proxies /api/* to core-api."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    def end_headers(self):
        # No heuristic caching: during development the files change
        # often and browsers would otherwise serve stale JS/HTML
        # (SimpleHTTPRequestHandler sends only Last-Modified).
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy("GET")
        else:
            super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            self._proxy("POST")
        else:
            self.send_error(405, "Method Not Allowed")

    def do_PUT(self):
        if self.path.startswith("/api/"):
            self._proxy("PUT")
        else:
            self.send_error(405, "Method Not Allowed")

    def do_DELETE(self):
        if self.path.startswith("/api/"):
            self._proxy("DELETE")
        else:
            self.send_error(405, "Method Not Allowed")

    def _proxy(self, method: str):
        """Forward the request to core-api and return the response."""
        url = f"{CORE_API_URL}{self.path}"
        log.debug("Proxy %s %s -> %s", method, self.path, url)

        # Read request body if present
        body = None
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length > 0:
            body = self.rfile.read(content_length)

        # Build the proxied request
        req = urllib.request.Request(url, data=body, method=method)
        for header in ("Content-Type", "Accept"):
            val = self.headers.get(header)
            if val:
                req.add_header(header, val)

        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp_body = resp.read()
                self.send_response(resp.status)
                for header, val in resp.headers.items():
                    if header.lower() not in ("transfer-encoding", "connection"):
                        self.send_header(header, val)
                self.end_headers()
                self.wfile.write(resp_body)
        except urllib.error.HTTPError as e:
            # Forward error responses from core-api
            resp_body = e.read()
            self.send_response(e.code)
            for header, val in e.headers.items():
                if header.lower() not in ("transfer-encoding", "connection"):
                    self.send_header(header, val)
            self.end_headers()
            self.wfile.write(resp_body)
        except Exception as e:
            log.error("Proxy error: %s", e)
            self.send_error(502, f"Bad Gateway: {e}")

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.address_string(), fmt % args)


def main():
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), KMCRequestHandler)
    log.info("KMC web server on port %d, proxying /api/* to %s", PORT, CORE_API_URL)
    log.info("Serving static files from %s", STATIC_DIR)
    server.serve_forever()


if __name__ == "__main__":
    main()
