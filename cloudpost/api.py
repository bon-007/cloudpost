"""
HTTP API server for cloudpost.

A thin JSON API over the Sender, so anything on the local machine
(scripts, cron jobs, web hooks, other services) can send email by
POSTing to localhost:2525/send.

Two implementations:
  - WSGI app (if werkzeug is installed) — more robust, supports
    middleware, easy to put behind gunicorn.
  - Stdlib fallback (http.server) — zero extra dependencies, fine
    for low-volume local use.

Auth is a simple Bearer token checked against config.api_token.
If no token is set, the server runs unauthenticated (fine for
localhost-only binding).
"""

import json
import logging
from typing import Optional

from .config import Config
from .sender import Sender, SendError
from . import __version__

logger = logging.getLogger("cloudpost.api")


# ── WSGI app (preferred, requires werkzeug) ─────────────────────

def create_app(config: Config):
    """Create a WSGI application."""
    sender = Sender(config)

    try:
        from werkzeug.wrappers import Request, Response
        from werkzeug.routing import Map, Rule
        from werkzeug.exceptions import HTTPException, NotFound
    except ImportError:
        raise ImportError(
            "werkzeug is required for the WSGI server. "
            "Install it with: pip install werkzeug"
        )

    url_map = Map([
        Rule("/send", endpoint="send", methods=["POST"]),
        Rule("/health", endpoint="health", methods=["GET"]),
        Rule("/", endpoint="index", methods=["GET"]),
    ])

    def check_auth(request) -> Optional[Response]:
        """Return an error Response if auth fails, None if OK."""
        if not config.api_token:
            return None
        auth = request.headers.get("Authorization", "")
        if auth == f"Bearer {config.api_token}":
            return None
        return Response(
            json.dumps({"error": "unauthorized"}),
            status=401,
            content_type="application/json",
        )

    def handle_send(request):
        auth_err = check_auth(request)
        if auth_err:
            return auth_err

        try:
            data = request.get_json(force=True)
        except Exception:
            return Response(
                json.dumps({"error": "invalid JSON"}),
                status=400,
                content_type="application/json",
            )

        # Validate required fields
        if not data.get("to"):
            return Response(
                json.dumps({"error": "missing required field: to"}),
                status=400,
                content_type="application/json",
            )
        if not data.get("subject"):
            return Response(
                json.dumps({"error": "missing required field: subject"}),
                status=400,
                content_type="application/json",
            )
        if not data.get("body") and not data.get("html"):
            return Response(
                json.dumps({"error": "missing required field: body or html"}),
                status=400,
                content_type="application/json",
            )

        try:
            result = sender.send(
                to=data["to"],
                subject=data["subject"],
                body=data.get("body", ""),
                from_addr=data.get("from"),
                reply_to=data.get("reply_to"),
                html=data.get("html"),
                mode=data.get("mode", "auto"),
            )
            return Response(
                json.dumps(result),
                status=200,
                content_type="application/json",
            )
        except SendError as e:
            logger.error(f"Send failed: {e}")
            return Response(
                json.dumps({"error": str(e)}),
                status=502,
                content_type="application/json",
            )

    def handle_health(request):
        return Response(
            json.dumps({
                "status": "ok",
                "version": __version__,
                "domain": config.domain,
            }),
            status=200,
            content_type="application/json",
        )

    def handle_index(request):
        return Response(
            json.dumps({
                "service": "cloudpost",
                "version": __version__,
                "endpoints": {
                    "POST /send": "Send an email",
                    "GET /health": "Health check",
                },
            }),
            status=200,
            content_type="application/json",
        )

    def application(environ, start_response):
        request = Request(environ)
        adapter = url_map.bind_to_environ(environ)
        try:
            endpoint, values = adapter.match()
            if endpoint == "send":
                response = handle_send(request)
            elif endpoint == "health":
                response = handle_health(request)
            elif endpoint == "index":
                response = handle_index(request)
            else:
                response = Response("Not Found", status=404)
        except HTTPException as e:
            response = Response(
                json.dumps({"error": str(e)}),
                status=e.code,
                content_type="application/json",
            )
        return response(environ, start_response)

    return application


# ── Stdlib fallback (no extra deps) ─────────────────────────────

from http.server import BaseHTTPRequestHandler


class CloudpostHandler(BaseHTTPRequestHandler):
    """
    Minimal HTTP handler using only stdlib.
    Set CloudpostHandler.config and CloudpostHandler.sender before use.
    """
    config: Config = None
    sender: Sender = None

    def log_message(self, format, *args):
        logger.info(format % args)

    def _check_auth(self) -> bool:
        if not self.config.api_token:
            return True
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {self.config.api_token}":
            return True
        self._respond(401, {"error": "unauthorized"})
        return False

    def _respond(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._respond(200, {
                "status": "ok",
                "version": __version__,
                "domain": self.config.domain,
            })
        elif self.path == "/":
            self._respond(200, {
                "service": "cloudpost",
                "version": __version__,
                "endpoints": {
                    "POST /send": "Send an email",
                    "GET /health": "Health check",
                },
            })
        else:
            self._respond(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/send":
            self._respond(404, {"error": "not found"})
            return

        if not self._check_auth():
            return

        content_length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(content_length)

        try:
            data = json.loads(raw)
        except Exception:
            self._respond(400, {"error": "invalid JSON"})
            return

        if not data.get("to"):
            self._respond(400, {"error": "missing required field: to"})
            return
        if not data.get("subject"):
            self._respond(400, {"error": "missing required field: subject"})
            return
        if not data.get("body") and not data.get("html"):
            self._respond(400, {"error": "missing required field: body or html"})
            return

        try:
            result = self.sender.send(
                to=data["to"],
                subject=data["subject"],
                body=data.get("body", ""),
                from_addr=data.get("from"),
                reply_to=data.get("reply_to"),
                html=data.get("html"),
                mode=data.get("mode", "auto"),
            )
            self._respond(200, result)
        except SendError as e:
            logger.error(f"Send failed: {e}")
            self._respond(502, {"error": str(e)})
