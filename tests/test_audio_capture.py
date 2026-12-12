import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

import audio_capture
from audio_capture import AudioCapture, find_loopback, float_to_pcm16, get_wav_header


class FakeRecorder:
    def __init__(self, fail_after=None):
        self.calls = 0
        self.fail_after = fail_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def record(self, numframes):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise RuntimeError("device lost")
        time.sleep(0.001)
        return np.full((numframes, 2), 0.5, dtype="float32")


class FakeSoundcard:
    """Etterligner soundcard-modulen: én høyttaler med loopback."""

    def __init__(self, recorders):
        self.recorders = list(recorders)
        self.speaker = SimpleNamespace(id="spk-1", name="Høyttalere")
        self.opened = 0

    def default_speaker(self):
        return self.speaker

    def get_microphone(self, id, include_loopback=False):
        if id != self.speaker.id:
            raise IndexError(id)
        mic = MagicMock()
        recorder = self.recorders[min(self.opened, len(self.recorders) - 1)]
        self.opened += 1
        mic.recorder.return_value = recorder
        return mic


def wait_for(predicate, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class WavAndPcmTests(unittest.TestCase):
    def test_wav_header_contains_expected_pcm_format(self):
        header = get_wav_header(44100, 2, 16)
        self.assertEqual(len(header), 44)
        self.assertEqual(header[:4], b"RIFF")
        self.assertEqual(header[8:12], b"WAVE")
        self.assertEqual(int.from_bytes(header[22:24], "little"), 2)
        self.assertEqual(int.from_bytes(header[24:28], "little"), 44100)
        self.assertEqual(int.from_bytes(header[34:36], "little"), 16)

    def test_pcm_conversion_clips_instead_of_wrapping(self):
        pcm = np.frombuffer(float_to_pcm16(np.array([[1.5, -1.5], [0.0, 0.5]])), dtype="<i2")
        self.assertEqual(list(pcm[:2]), [32767, -32767])
        self.assertEqual(pcm[2], 0)
        self.assertGreater(pcm[3], 16000)


class FindLoopbackTests(unittest.TestCase):
    def test_windows_uses_speaker_id(self):
        sc = MagicMock()
        find_loopback(sc, SimpleNamespace(id="abc"), platform="win32")
        sc.get_microphone.assert_called_once_with("abc", include_loopback=True)

    def test_linux_prefers_monitor_source(self):
        sc = MagicMock()
        find_loopback(sc, SimpleNamespace(id="alsa_output.pci"), platform="linux")
        sc.get_microphone.assert_called_once_with("alsa_output.pci.monitor", include_loopback=True)

    def test_linux_falls_back_to_speaker_id(self):
        sc = MagicMock()
        sc.get_microphone.side_effect = [IndexError("nope"), "mic"]
        self.assertEqual(find_loopback(sc, SimpleNamespace(id="x"), platform="linux"), "mic")

    def test_macos_uses_blackhole(self):
        sc = MagicMock()
        blackhole = SimpleNamespace(name="BlackHole 2ch")
        sc.all_microphones.return_value = [SimpleNamespace(name="MacBook Mic"), blackhole]
        self.assertIs(find_loopback(sc, None, platform="darwin"), blackhole)

    def test_macos_without_virtual_device_explains_what_to_do(self):
        sc = MagicMock()
        sc.all_microphones.return_value = [SimpleNamespace(name="MacBook Mic")]
        with self.assertRaisesRegex(RuntimeError, "BlackHole"):
            find_loopback(sc, None, platform="darwin")


def make_capture(sc, **kwargs):
    # Fast plattform: det falske lydkortet etterligner Windows-oppførselen,
    # uansett hvilket OS testene kjører på.
    return AudioCapture(soundcard_module=sc, platform="win32", **kwargs)


class AudioCaptureTests(unittest.TestCase):
    def test_subscriber_receives_pcm_and_capture_stops_without_subscribers(self):
        capture = make_capture(FakeSoundcard([FakeRecorder()]))
        q = capture.subscribe()
        try:
            chunk = q.get(timeout=2)
            self.assertEqual(len(chunk), audio_capture.CHUNK_FRAMES * audio_capture.BYTES_PER_FRAME)
        finally:
            capture.unsubscribe(q)
            capture.stop()
        self.assertFalse(capture._thread.is_alive())

    def test_recovers_after_recording_error(self):
        errors = []
        recovered = threading.Event()
        sc = FakeSoundcard([FakeRecorder(fail_after=2), FakeRecorder()])
        capture = make_capture(sc, on_error=errors.append, on_recovered=recovered.set)
        q = capture.subscribe()
        try:
            self.assertTrue(recovered.wait(3), "opptaket ble ikke gjenopprettet")
            self.assertTrue(any("device lost" in e for e in errors))
            self.assertEqual(sc.opened, 2)
            q.get(timeout=2)
        finally:
            capture.unsubscribe(q)
            capture.stop()

    def test_slow_client_queue_is_bounded(self):
        capture = make_capture(FakeSoundcard([FakeRecorder()]))
        q = capture.subscribe()
        try:
            self.assertTrue(wait_for(q.full))
            time.sleep(0.05)
            self.assertLessEqual(q.qsize(), audio_capture.CLIENT_QUEUE_CHUNKS)
        finally:
            capture.unsubscribe(q)
            capture.stop()


if __name__ == "__main__":
    unittest.main()
