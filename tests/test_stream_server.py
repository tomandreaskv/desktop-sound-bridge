import queue
import socket
import unittest

import audio_capture
from stream_server import StreamServer, create_app


class StubCapture:
    def __init__(self, chunks=()):
        self.q = queue.Queue()
        for c in chunks:
            self.q.put(c)
        self.subscribed = 0
        self.unsubscribed = 0

    def subscribe(self):
        self.subscribed += 1
        return self.q

    def unsubscribe(self, q):
        self.unsubscribed += 1


class StreamRouteTests(unittest.TestCase):
    def test_wrong_token_is_rejected_without_starting_capture(self):
        capture = StubCapture()
        client = create_app(capture, "secret").test_client()
        for path in ("/stream.wav", "/wrong/stream.wav", "/stream.wav?token=secret"):
            self.assertEqual(client.get(path).status_code, 404, path)
        self.assertEqual(capture.subscribed, 0)

    def test_stream_sends_header_then_audio(self):
        capture = StubCapture([b"pcm-data"])
        client = create_app(capture, "secret").test_client()
        response = client.get("/secret/stream.wav", buffered=False)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "audio/x-wav")
        body = iter(response.response)
        self.assertTrue(next(body).startswith(b"RIFF"))
        self.assertEqual(next(body), b"pcm-data")
        response.close()
        self.assertEqual(capture.unsubscribed, 1)

    def test_stream_sends_silence_when_capture_stalls(self):
        capture = StubCapture()
        client = create_app(capture, "secret").test_client()
        response = client.get("/secret/stream.wav", buffered=False)
        body = iter(response.response)
        next(body)  # header
        chunk = next(body)
        self.assertGreater(len(chunk), 0)
        self.assertEqual(chunk, bytes(len(chunk)))
        self.assertEqual(len(chunk) % audio_capture.BYTES_PER_FRAME, 0)
        response.close()

    def test_data_delivery_and_client_changes_are_tracked(self):
        capture = StubCapture([b"x", b"y"])
        server = StreamServer(capture)
        changes = []
        server.on_client_change = lambda: changes.append(server.active_clients)
        self.assertIsNone(server.seconds_since_data())
        response = server.app.test_client().get(f"/{server.token}/stream.wav", buffered=False)
        body = iter(response.response)
        next(body)  # header
        next(body)  # "x" – leveres når neste bit hentes
        next(body)
        self.assertLess(server.seconds_since_data(), 1.0)
        response.close()
        self.assertEqual(changes, [1, 0])
        self.assertIsNotNone(server.last_disconnect_time)

    def test_connections_are_counted(self):
        capture = StubCapture([b"x"])
        server = StreamServer(capture)
        client = server.app.test_client()
        response = client.get(f"/{server.token}/stream.wav", buffered=False)
        body = iter(response.response)
        next(body)
        self.assertEqual(server.connections_total, 1)
        self.assertEqual(server.active_clients, 1)
        response.close()
        self.assertEqual(server.active_clients, 0)


class StreamServerTests(unittest.TestCase):
    def test_falls_back_to_free_port_when_busy(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            busy_port = busy.getsockname()[1]
            server = StreamServer(StubCapture(), port=busy_port, host="127.0.0.1")
            server.start()
            try:
                self.assertNotEqual(server.port, busy_port)
                url = server.url_for("10.0.0.5")
                self.assertEqual(url, f"http://10.0.0.5:{server.port}/{server.token}/stream.wav")
                self.assertNotIn(server.token, server.public_url_for("10.0.0.5"))
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main()
