"""Command-line entry point and loopback-only web dashboard."""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from .core import Monitor, load_config, serialize


def main(argv=None):
    parser = argparse.ArgumentParser(description="Monitor trusted HLS and RTMP endpoints locally.")
    parser.add_argument("--config", default="config.json", help="configuration JSON")
    parser.add_argument("--once", action="store_true", help="one poll; exit 1 for down/stalled streams")
    parser.add_argument("--json", action="store_true", help="JSON lines rather than human-readable output")
    parser.add_argument("--dashboard", action="store_true", help="serve a read-only dashboard on loopback")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.once and args.dashboard:
        parser.error("--once and --dashboard cannot be combined")
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1–65535")
    try:
        monitor = Monitor(load_config(args.config))
    except (OSError, ValueError) as error:
        # JSON decode text can reveal data if displayed; report a generic message.
        print("Invalid configuration. Check file location and refer to config.example.json.", file=sys.stderr)
        return 2
    latest = {"streams": [], "events": [], "interval": monitor.config.interval}
    lock = threading.Lock()
    history = deque(maxlen=100)
    server = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            if self.path == "/":
                content = files("streammonitor").joinpath("dashboard.html").read_bytes()
                mime = "text/html; charset=utf-8"
            elif self.path == "/api/state":
                with lock:
                    content = json.dumps(latest).encode()
                mime = "application/json; charset=utf-8"
            else:
                self.send_error(404)
                return
            # Reject cross-origin requests and disallow embedding. The UI is intentionally local.
            host = self.headers.get("Host", "")
            accepted_hosts = {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}
            if host not in accepted_hosts:
                self.send_error(403)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(content)

    if args.dashboard:
        try:
            server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        except OSError:
            print("Could not bind local dashboard port.", file=sys.stderr)
            return 2
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"Dashboard: http://127.0.0.1:{args.port}", file=sys.stderr)
    try:
        while True:
            results, events = monitor.poll()
            history.extend(events)
            with lock:
                latest.update(serialize(results, list(reversed(history))))
            if args.json:
                print(json.dumps(serialize(results, events), ensure_ascii=False), flush=True)
            else:
                for r in results:
                    print(f"{r.status.upper():<8} {r.name}  {r.latency_ms} ms  {r.detail}", flush=True)
                for event in events:
                    print(f"EVENT {event['name']}: {event['from'] or 'initial'} -> {event['to']}", flush=True)
            if args.once:
                return int(any(r.status != "up" for r in results))
            time.sleep(monitor.config.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        if server:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
