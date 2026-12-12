"""Opptak av systemlyd (loopback) og fordeling til strømmeklienter.

Én bakgrunnstråd tar opp lyd og deler den ut til alle tilkoblede klienter.
Tråden overlever feil: hvis lydenheten forsvinner eller standard
avspillingsenhet byttes, åpnes opptaket på nytt i stedet for at strømmen dør.
"""

import logging
import queue
import sys
import threading
import time
import warnings

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 44100
CHANNELS = 2
BITS_PER_SAMPLE = 16
BYTES_PER_FRAME = CHANNELS * BITS_PER_SAMPLE // 8

# ~46 ms per bit. Små biter gir jevn flyt; Sonos bufrer selv.
CHUNK_FRAMES = 2048
CHUNK_SECONDS = CHUNK_FRAMES / SAMPLE_RATE

# Maks ~1 sekund med lyd i kø per klient. Blir klienten hengende etter,
# kastes de eldste bitene slik at forsinkelsen ikke vokser for alltid.
CLIENT_QUEUE_CHUNKS = int(1.0 / CHUNK_SECONDS) + 1

DEVICE_CHECK_INTERVAL = 2.0
MAX_RETRY_DELAY = 5.0


def get_wav_header(sample_rate=SAMPLE_RATE, channels=CHANNELS, bits_per_sample=BITS_PER_SAMPLE):
    """WAV-header for en uendelig strøm (datastørrelsen settes til maks)."""
    data_size = 0x7FFFFFFF
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)

    header = bytearray()
    header.extend(b"RIFF")
    header.extend((data_size + 36).to_bytes(4, "little"))
    header.extend(b"WAVE")
    header.extend(b"fmt ")
    header.extend((16).to_bytes(4, "little"))
    header.extend((1).to_bytes(2, "little"))
    header.extend(channels.to_bytes(2, "little"))
    header.extend(sample_rate.to_bytes(4, "little"))
    header.extend(byte_rate.to_bytes(4, "little"))
    header.extend(block_align.to_bytes(2, "little"))
    header.extend(bits_per_sample.to_bytes(2, "little"))
    header.extend(b"data")
    header.extend(data_size.to_bytes(4, "little"))
    return bytes(header)


def float_to_pcm16(data):
    """Gjør om flyttall (-1.0..1.0) til 16-bit PCM.

    Verdiene klippes først: uten klipping vil lyd over 1.0 "rulle rundt"
    og gi høye smell og knitring.
    """
    clipped = np.clip(data, -1.0, 1.0)
    return (clipped * 32767).astype("<i2").tobytes()


def silence(seconds):
    frames = max(1, int(SAMPLE_RATE * seconds))
    return bytes(frames * BYTES_PER_FRAME)


def load_soundcard():
    """Importer soundcard.

    Kall denne fra hovedtråden ved oppstart: på Windows initialiserer
    soundcard COM i tråden som importerer den, og den tråden må leve hele
    kjøretiden.
    Importen ligger her (ikke øverst i filen) slik at modulen kan testes uten
    lydkort.
    """
    import soundcard

    try:
        from soundcard.mediafoundation import SoundcardRuntimeWarning

        warnings.filterwarnings("ignore", category=SoundcardRuntimeWarning)
    except ImportError:
        pass
    return soundcard


MAC_VIRTUAL_DEVICES = ("BlackHole", "Soundflower", "Loopback Audio")


def find_loopback(sc, speaker, platform=None):
    """Finn opptakskilden som gir det `speaker` spiller av.

    * Windows: WASAPI loopback har samme ID som høyttaleren.
    * Linux (PulseAudio/PipeWire): monitor-kilden heter `<id>.monitor`.
    * macOS: har ingen innebygd loopback. Brukeren må installere en
      virtuell lydenhet (f.eks. BlackHole) og sende lyden dit.
    """
    platform = platform or sys.platform
    if platform == "darwin":
        for mic in sc.all_microphones():
            if any(name.lower() in mic.name.lower() for name in MAC_VIRTUAL_DEVICES):
                return mic
        raise RuntimeError(
            "macOS kan ikke ta opp systemlyd direkte. Installer BlackHole "
            "(https://existential.audio/blackhole/) og velg den som lydutgang, "
            "eventuelt via en «Fleruttaksenhet» i Lyd-MIDI-oppsett."
        )
    if platform.startswith("linux"):
        try:
            return sc.get_microphone(f"{speaker.id}.monitor", include_loopback=True)
        except Exception:
            pass  # Prøv vanlig oppslag under.
    return sc.get_microphone(speaker.id, include_loopback=True)


class AudioCapture:
    """Tar opp systemlyd i én tråd og deler den ut til abonnenter."""

    def __init__(self, soundcard_module=None, on_error=None, on_recovered=None, platform=None):
        self._sc = soundcard_module
        self._platform = platform
        self.on_error = on_error
        self.on_recovered = on_recovered
        self._lock = threading.Lock()
        self._subscribers = set()
        self._thread = None
        self._stop = threading.Event()
        self.device_name = None

    # --- Abonnement ---------------------------------------------------

    def subscribe(self):
        q = queue.Queue(maxsize=CLIENT_QUEUE_CHUNKS)
        with self._lock:
            self._subscribers.add(q)
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="audio-capture", daemon=True)
                self._thread.start()
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subscribers.discard(q)
            if not self._subscribers:
                self._stop.set()

    @property
    def subscriber_count(self):
        with self._lock:
            return len(self._subscribers)

    def stop(self, timeout=2.0):
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    # --- Opptak -------------------------------------------------------

    def _broadcast(self, chunk):
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(chunk)
            except queue.Full:
                # Klienten henger etter: kast den eldste biten.
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(chunk)
                except queue.Full:
                    pass

    def _report_error(self, message):
        log.warning(message)
        if self.on_error is not None:
            try:
                self.on_error(message)
            except Exception:
                log.exception("Feil i on_error-callback")

    def _run(self):
        if self._sc is None:
            try:
                self._sc = load_soundcard()
            except Exception as e:
                self._report_error(f"Kunne ikke laste lydbiblioteket: {e}")
                return

        retry_delay = 0.5
        had_error = False
        while not self._stop.is_set():
            try:
                speaker = self._sc.default_speaker()
                mic = find_loopback(self._sc, speaker, self._platform)
                self.device_name = speaker.name
                log.info("Starter lydopptak fra: %s", speaker.name)
                with mic.recorder(samplerate=SAMPLE_RATE, channels=CHANNELS) as recorder:
                    if had_error:
                        had_error = False
                        retry_delay = 0.5
                        log.info("Lydopptaket fungerer igjen")
                        if self.on_recovered is not None:
                            self.on_recovered()
                    self._record_until_change(recorder, speaker.id)
            except Exception as e:
                had_error = True
                self._report_error(f"Lydopptaket feilet, prøver igjen: {e}")
                # Vent før nytt forsøk, men avbryt straks hvis vi skal stoppe.
                if self._stop.wait(retry_delay):
                    break
                retry_delay = min(retry_delay * 2, MAX_RETRY_DELAY)
        log.info("Lydopptak stoppet")

    def _record_until_change(self, recorder, device_id):
        """Ta opp til vi skal stoppe eller standard avspillingsenhet byttes."""
        next_device_check = time.monotonic() + DEVICE_CHECK_INTERVAL
        while not self._stop.is_set():
            data = recorder.record(numframes=CHUNK_FRAMES)
            self._broadcast(float_to_pcm16(data))

            now = time.monotonic()
            if now >= next_device_check:
                next_device_check = now + DEVICE_CHECK_INTERVAL
                try:
                    current_id = self._sc.default_speaker().id
                except Exception:
                    current_id = device_id
                if current_id != device_id:
                    log.info("Standard lydenhet er byttet, åpner opptaket på nytt")
                    return
