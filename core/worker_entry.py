"""Cloud Run entrypoint for the Celery worker.

A Cloud Run *service* must answer on $PORT, so a tiny health listener runs in a thread while the
worker (with embedded beat) runs in the main thread. Keep max-instances at 1 so only one beat runs.
"""

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class _Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def make_health_server(port: int) -> HTTPServer:
    return HTTPServer(("0.0.0.0", port), _Health)  # noqa: S104 - Cloud Run requires all interfaces


def main() -> None:  # pragma: no cover - exercised by running the container
    server = make_health_server(int(os.environ.get("PORT", "8080")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    from loopdesk.celery import app

    app.worker_main(
        [
            "worker",
            "--loglevel=INFO",
            "--beat",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            "--schedule-filename=/tmp/celerybeat-schedule",
            f"--concurrency={os.environ.get('CELERY_CONCURRENCY', '2')}",
        ]
    )


if __name__ == "__main__":  # pragma: no cover
    main()
