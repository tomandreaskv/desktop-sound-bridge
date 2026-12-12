"""HTTP-server som leverer systemlyden som en WAV-strøm til Sonos."""

import hmac
import logging
import queue
import secrets
import threading
import time

from flask import Flask, Response, abort
from werkzeug.serving import make_server

from audio_capture import get_wav_header, silence

log = logging.getLogger(__name__)

DEFAULT_PORT = 5000

# Kommer det ikke lyd fra opptaket innen denne tiden, sendes stillhet
# slik at Sonos ikke gir opp og kobler fra.
SILENCE_FILL_AFTER = 0.5


def create_app(capture, token, on_connect=None, on_disconnect=None):
    app = Flask(__name__)

    # Nøkkelen ligger i stien, ikke i en ?query. Sonos ser da en
    # vanlig URL som slutter på .wav.
    @app.route("/<client_token>/stream.wav")
    def live_stream(client_token):
        if not hmac.compare_digest(client_token, token):
            abort(404)
        return Response(_stream(capture, on_connect, on_disconnect), mimetype="audio/x-wav")

    return app


def _stream(capture, on_connect, on_disconnect):
    q = capture.subscribe()
    if on_connect is not None:
        on_connect()
    try:
        yield get_wav_header()
        fill = silence(SILENCE_FILL_AFTER)
        while True:
            try:
                yield q.get(timeout=SILENCE_FILL_AFTER)
            except queue.Empty:
                yield fill
    finally:
        capture.unsubscribe(q)
        if on_disconnect is not None:
            on_disconnect()


class StreamServer:
    """Kjører Flask-appen i en bakgrunnstråd og holder styr på tilkoblinger."""

    def __init__(self, capture, port=DEFAULT_PORT, host="0.0.0.0"):
        self.token = secrets.token_urlsafe(24)
        self._host = host
        self._preferred_port = port
        self._server = None
        self._thread = None
        self._lock = threading.Lock()
        self._active = 0
        self._connections_total = 0
        self.last_connect_time = None
        self.app = create_app(capture, self.token, self._on_connect, self._on_disconnect)

    def _on_connect(self):
        with self._lock:
            self._active += 1
            self._connections_total += 1
            self.last_connect_time = time.monotonic()
        log.info("Sonos koblet til strømmen (%d aktive)", self._active)

    def _on_disconnect(self):
        with self._lock:
            self._active -= 1
        log.info("Sonos koblet fra strømmen (%d aktive)", self._active)

    @property
    def active_clients(self):
        with self._lock:
            return self._active

    @property
    def connections_total(self):
        with self._lock:
            return self._connections_total

    @property
    def port(self):
        return self._server.server_port if self._server is not None else None

    def _make_server(self, port):
        # Werkzeug kaller sys.exit(1) (ikke OSError) når porten er opptatt.
        try:
            return make_server(self._host, port, self.app, threaded=True)
        except SystemExit as e:
            raise OSError(f"Kunne ikke lytte på port {port}") from e

    def start(self):
        """Start serveren. Er porten opptatt, velges en ledig port automatisk."""
        try:
            self._server = self._make_server(self._preferred_port)
        except OSError as e:
            log.warning("Port %s er opptatt (%s), bruker en ledig port", self._preferred_port, e)
            self._server = self._make_server(0)
        self._thread = threading.Thread(target=self._server.serve_forever, name="stream-server", daemon=True)
        self._thread.start()
        log.info("Strømmeserver lytter på port %s", self.port)

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def url_for(self, local_ip):
        return f"http://{local_ip}:{self.port}/{self.token}/stream.wav"

    def public_url_for(self, local_ip):
        """Adressen uten nøkkel, til visning og logging."""
        return f"http://{local_ip}:{self.port}/…/stream.wav"
