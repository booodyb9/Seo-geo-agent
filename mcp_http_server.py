#!/usr/bin/env python3
"""HTTPS-ready HTTP transport for the SEO/GEO MCP server.

POST /mcp accepts JSON-RPC requests and delegates to SeoMcpServer.
GET /health returns a small status payload.

Authentication: when SEO_MCP_TOKEN is set (or --token-env names a set
variable), every /mcp request must carry `Authorization: Bearer <token>`.
Rotate or remove the token to disconnect callers immediately.

TLS: pass --cert and --key for direct HTTPS, or run plain HTTP behind a
TLS-terminating host (Manufact, Cloudflare, Caddy, Nginx).
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mcp_server import SERVER_NAME, SERVER_VERSION, SeoMcpServer


def make_handler(server: SeoMcpServer, token: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # keep logs quiet
            pass

        def _send_json(self, status: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if not token:
                return True
            header = self.headers.get("Authorization", "")
            prefix = "Bearer "
            if not header.startswith(prefix):
                return False
            return hmac.compare_digest(header[len(prefix):].strip(), token)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"ok": True, "server": SERVER_NAME, "version": SERVER_VERSION})
            elif self.path == "/mcp":
                self._send_json(
                    405,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "Method not allowed: use POST for MCP requests"}},
                    headers={"Allow": "POST"},
                )
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path != "/mcp":
                self._send_json(404, {"error": "not found"})
                return
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                request = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                return
            response = server.handle(request)
            if response is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send_json(200, response)

    return Handler


def make_server(host: str, port: int, report: str, plan: str = "full", token: str = "") -> ThreadingHTTPServer:
    mcp = SeoMcpServer(report, plan=plan)
    return ThreadingHTTPServer((host, port), make_handler(mcp, token))


def main() -> int:
    parser = argparse.ArgumentParser(description="SEO/GEO MCP HTTP server")
    parser.add_argument("--report", required=True)
    parser.add_argument("--plan", choices=["full", "free"], default="full")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--token-env", default="SEO_MCP_TOKEN")
    parser.add_argument("--cert", default="")
    parser.add_argument("--key", default="")
    args = parser.parse_args()

    token = os.environ.get(args.token_env, "")
    httpd = make_server(args.host, args.port, args.report, plan=args.plan, token=token)
    scheme = "http"
    if args.cert and args.key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.cert, args.key)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        scheme = "https"
    print(f"{scheme}://{args.host}:{args.port}/mcp", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
