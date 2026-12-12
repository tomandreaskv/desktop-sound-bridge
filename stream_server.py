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


def create_app(capture, token, on_connect=None, on_disconnect=None, on_sent=None):
    app = Flask(__name__)

    # Nøkkelen ligger i stien, ikke i en ?query. Sonos ser da en
    # vanlig URL som slutter på .wav.
    @app.route("/<client_token>/stream.wav")
    def live_stream(client_token):
        if not hmac.compare_digest(client_token, token):
            abort(404)
        return Response(_stream(capture, on_connect, on_disconnect, on_sent), mimetype="audio/x-wav")

    return app


def _stream(capture, on_connect, on_disconnect, on_sent=None):
    q = capture.subscribe()
    if on_connect is not None:
        on_connect()
    try:
        yield get_wav_header()
        fill = silence(SILENCE_FILL_AFTER)
        while True:
            try:
                chunk = q.get(timeout=SILENCE_FILL_AFTER)
            except queue.Empty:
                chunk = fill
            # yield returnerer først når forrige bit er levert til nettverket.
            # Tar Sonos ikke imot (f.eks. ved nettverksbrudd), blir vi stående her.
            yield chunk
            if on_sent is not None:
                on_sent()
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
        self.last_disconnect_time = None
        self.last_data_time = None
        # Kalles (fra servertråden) hver gang en klient kobler til eller fra.
        self.on_client_change = None
        self.app = create_app(capture, self.token, self._on_connect, self._on_disconnect, self._on_sent)

    def _on_connect(self):
        with self._lock:
            self._active += 1
            self._connections_total += 1
            self.last_connect_time = time.monotonic()
        log.info("Sonos koblet til strømmen (%d aktive)", self._active)
        self._notify()

    def _on_disconnect(self):
        with self._lock:
            self._active -= 1
            self.last_disconnect_time = time.monotonic()
        log.info("Sonos koblet fra strømmen (%d aktive)", self._active)
        self._notify()

    def _on_sent(self):
        self.last_data_time = time.monotonic()

    def seconds_since_data(self, now=None):
        """Sekunder siden Sonos sist tok imot lyd (None hvis aldri)."""
        if self.last_data_time is None:
            return None
        return (now if now is not None else time.monotonic()) - self.last_data_time

    def _notify(self):
        if self.on_client_change is not None:
            try:
                self.on_client_change()
            except Exception:
                log.exception("Feil i on_client_change")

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
