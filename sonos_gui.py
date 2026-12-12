"""Desktop Sound Bridge – strømmer systemlyden fra PC-en til Sonos."""

import concurrent.futures
import logging
import os
import platform
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import app_support
import sonos_control
from audio_capture import AudioCapture, load_soundcard
from stream_server import StreamServer

APP_NAME = "Desktop Sound Bridge"
APP_VERSION = "0.2.0-dev"

WATCHDOG_INTERVAL_MS = 3000
VOLUME_DEBOUNCE_MS = 200
CONTACT_LOST_GIVE_UP = 60.0  # sek. uten svar fra høyttaleren før vi gir opp
RESTART_RESET_AFTER = 60.0

log = logging.getLogger("sonos_gui")

if sys.platform == "win32":
    FIREWALL_STEPS = (
        "1. Tillat Desktop Sound Bridge i Windows-brannmuren for private nettverk "
        "(Windows Sikkerhet → Brannmur → Tillat en app gjennom brannmuren).\n"
        "2. Sjekk at nettverket ditt er satt til «Privat», ikke «Offentlig».\n"
    )
elif sys.platform == "darwin":
    FIREWALL_STEPS = (
        "1. Tillat innkommende tilkoblinger for appen (Systeminnstillinger → "
        "Nettverk → Brannmur → Valg).\n"
        "2. Gi appen tilgang til «Lokalt nettverk» (Personvern og sikkerhet).\n"
    )
else:
    FIREWALL_STEPS = (
        "1. Åpne porten i brannmuren, f.eks. «sudo ufw allow {port}/tcp».\n"
        "2. Kjører du i WSL, når ikke Sonos inn til WSL. Kjør appen i Windows i stedet.\n"
    )

FIREWALL_HELP = (
    "Sonos fikk ikke hentet lyden fra PC-en. Dette skyldes nesten alltid "
    "brannmuren eller nettverksoppsettet:\n\n"
    + FIREWALL_STEPS
    + "3. Sjekk at PC-en og Sonos er på samme nettverk (ikke gjestenett, og slå av VPN).\n\n"
    "Sonos prøvde å nå: {url}"
)


class SonosApp:
    def __init__(self, root, server, capture, settings, server_error=None):
        self.root = root
        self.server = server
        self.capture = capture
        self.settings = settings
        self.server_ready = server_error is None

        self.ui_queue = queue.Queue()
        self.worker = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="sonos")

        self.speakers = {}
        self.scanning = False
        self.state = "idle"
        self.active_name = None
        self.active_speaker = None
        self.coordinator = None
        self.stream_url = None
        self.play_started = 0.0
        self.connections_at_start = 0
        self.restarts = 0
        self.last_restart = 0.0
        self.contact_lost_since = None
        self.watchdog_id = None
        self.audio_problem = None
        self.volume_after_id = None

        capture.on_error = lambda msg: self.call_ui(self._on_audio_error, msg)
        capture.on_recovered = lambda: self.call_ui(self._on_audio_recovered)
        if server is not None:
            server.on_client_change = lambda: self.call_ui(self._on_client_change)

        self._build_ui()
        self._poll_ui_queue()

        if not self.server_ready:
            self._set_status("Strømmeserveren kunne ikke starte.")
            messagebox.showerror("Strømmeserver utilgjengelig", f"Kunne ikke starte strømmeserveren:\n{server_error}")
        self.scan_speakers()

    # ------------------------------------------------------------------
    # Oppsett av vinduet
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = self.root
        root.title(APP_NAME)
        root.geometry("440x400")
        root.resizable(False, False)
        try:
            icon = app_support.resource_path("logo-2.ico")
            if os.path.exists(icon):
                root.iconbitmap(icon)
        except Exception:
            pass

        menubar = tk.Menu(root)
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="Legg til høyttaler via IP…", command=self.add_speaker_by_ip)
        file_menu.add_separator()
        file_menu.add_command(label="Avslutt", command=self.close_app)
        menubar.add_cascade(label="Fil", menu=file_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Feilsøking", command=self.show_troubleshooting)
        help_menu.add_command(label="Åpne loggmappe", command=self.open_log_folder)
        help_menu.add_separator()
        help_menu.add_command(label="Om programmet", command=self.show_about)
        menubar.add_cascade(label="Hjelp", menu=help_menu)
        root.config(menu=menubar)

        ttk.Label(root, text=APP_NAME, font=("Arial", 14, "bold")).pack(pady=15)

        frame_speakers = ttk.LabelFrame(root, text=" Velg høyttaler ", padding=10)
        frame_speakers.pack(fill="x", padx=20, pady=5)
        self.combo_speakers = ttk.Combobox(frame_speakers, state="readonly", width=30)
        self.combo_speakers.pack(side="left", padx=5)
        self.combo_speakers.bind("<<ComboboxSelected>>", lambda _e: self._update_controls())
        self.btn_scan = ttk.Button(frame_speakers, text="Søk", command=self.scan_speakers)
        self.btn_scan.pack(side="right", padx=5)

        frame_vol = ttk.LabelFrame(root, text=" Volum ", padding=10)
        frame_vol.pack(fill="x", padx=20, pady=10)
        self.vol_label = ttk.Label(frame_vol, width=4, anchor="e")
        self.vol_label.pack(side="right")
        self.vol_slider = ttk.Scale(frame_vol, from_=0, to=100, orient="horizontal", command=self.change_volume)
        self.vol_slider.set(self.settings.get("volume", 20))
        self.vol_slider.pack(fill="x", padx=5)
        self.vol_label.config(text=str(int(self.vol_slider.get())))

        frame_btn = ttk.Frame(root, padding=10)
        frame_btn.pack(fill="x", padx=20, pady=10)
        self.btn_start = ttk.Button(frame_btn, text="Start strømming", command=self.start_streaming)
        self.btn_start.pack(side="left", expand=True, fill="x", padx=5)
        self.btn_stop = ttk.Button(frame_btn, text="Stopp", command=self.stop_streaming)
        self.btn_stop.pack(side="right", expand=True, fill="x", padx=5)

        self.status_label = ttk.Label(root, text="", font=("Arial", 9, "italic"), wraplength=400, justify="center")
        self.status_label.pack(pady=10)

        self._update_controls()

    # ------------------------------------------------------------------
    # Tråd-trygg kommunikasjon med GUI-et
    # ------------------------------------------------------------------

    def call_ui(self, fn, *args):
        """Kjør `fn` i GUI-tråden. Trygg å kalle fra hvilken som helst tråd."""
        self.ui_queue.put((fn, args))

    def _poll_ui_queue(self):
        while True:
            try:
                fn, args = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception:
                log.exception("Feil i GUI-callback")
        self.root.after(50, self._poll_ui_queue)

    def run_bg(self, fn, on_success=None, on_error=None):
        """Kjør Sonos-kall i bakgrunnen (ett om gangen) og svar i GUI-tråden."""

        def task():
            try:
                result = fn()
            except Exception as e:
                log.warning("Sonos-kall feilet: %s", e, exc_info=True)
                if on_error is not None:
                    self.call_ui(on_error, e)
                return
            if on_success is not None:
                self.call_ui(on_success, result)

        return self.worker.submit(task)

    # ------------------------------------------------------------------
    # Tilstand og knapper
    # ------------------------------------------------------------------

    def _set_status(self, text):
        self.status_label.config(text=text)

    def _set_state(self, state):
        log.info("Tilstand: %s -> %s", self.state, state)
        self.state = state
        self._update_controls()

    def _update_controls(self):
        idle = self.state == "idle"
        has_speaker = bool(self.combo_speakers.get()) and self.combo_speakers.get() in self.speakers
        self.btn_start.config(state="normal" if idle and has_speaker and self.server_ready else "disabled")
        self.btn_stop.config(state="normal" if self.state == "playing" else "disabled")
        self.combo_speakers.config(state="readonly" if idle and not self.scanning else "disabled")
        self.btn_scan.config(state="normal" if idle and not self.scanning else "disabled")

    def _reset_to_idle(self, status):
        self._cancel_watchdog()
        self.coordinator = None
        self.active_speaker = None
        self.active_name = None
        self.stream_url = None
        self._set_state("idle")
        self._set_status(status)

    # ------------------------------------------------------------------
    # Søk etter høyttalere
    # ------------------------------------------------------------------

    def scan_speakers(self):
        if self.scanning or self.state != "idle":
            return
        self.scanning = True
        self._update_controls()
        self._set_status("Søker etter Sonos-høyttalere…")
        manual_ips = list(self.settings.get("manual_ips", []))

        def discover():
            found = []
            error = None
            try:
                found = [(sp.player_name, sp) for sp in sonos_control.discover_speakers()]
            except Exception as e:
                log.warning("Søk etter høyttalere feilet: %s", e, exc_info=True)
                error = e
            known_ips = {sp.ip_address for _, sp in found}
            for ip in manual_ips:
                if ip in known_ips:
                    continue
                try:
                    sp = sonos_control.speaker_from_ip(ip)
                    found.append((sp.player_name, sp))
                except Exception as e:
                    log.warning("Fant ikke høyttaler på %s: %s", ip, e)
            self.call_ui(self._finish_scan, found, error)

        threading.Thread(target=discover, name="discovery", daemon=True).start()

    def _finish_scan(self, found, error):
        self.scanning = False
        self.speakers = {}
        names = [name for name, _ in found]
        for name, sp in found:
            label = name if names.count(name) == 1 else f"{name} ({sp.ip_address})"
            self.speakers[label] = sp

        labels = list(self.speakers)
        self.combo_speakers["values"] = labels
        last = self.settings.get("last_speaker")
        if last in self.speakers:
            self.combo_speakers.set(last)
        elif labels:
            self.combo_speakers.current(0)
        else:
            self.combo_speakers.set("")

        if labels:
            self._set_status(f"Fant {len(labels)} høyttaler(e).")
        elif error is not None:
            self._set_status(f"Søket feilet: {error}")
        else:
            self._set_status(
                "Fant ingen Sonos-høyttalere. Sjekk at PC-en er på samme nettverk, "
                "eller legg til høyttaleren via IP (Fil-menyen)."
            )
        self._update_controls()

    def add_speaker_by_ip(self):
        ip = simpledialog.askstring(
            "Legg til høyttaler",
            "IP-adressen til Sonos-høyttaleren\n(finnes i Sonos-appen under Innstillinger → System → Om):",
            parent=self.root,
        )
        if not ip:
            return
        self._set_status(f"Kobler til {ip}…")

        def on_success(result):
            name, sp = result
            ips = self.settings.setdefault("manual_ips", [])
            if sp.ip_address not in ips:
                ips.append(sp.ip_address)
            self.settings["last_speaker"] = name
            app_support.save_settings(self.settings)
            self.speakers[name] = sp
            self.combo_speakers["values"] = list(self.speakers)
            self.combo_speakers.set(name)
            self._set_status(f"La til {name}.")
            self._update_controls()

        def on_error(e):
            self._set_status("Fant ingen Sonos-høyttaler på den adressen.")
            messagebox.showerror("Feil", f"Fant ingen Sonos-høyttaler på {ip}:\n{e}")

        def connect():
            sp = sonos_control.speaker_from_ip(ip)
            return sp.player_name, sp

        self.run_bg(connect, on_success, on_error)

    # ------------------------------------------------------------------
    # Start / stopp
    # ------------------------------------------------------------------

    def start_streaming(self):
        name = self.combo_speakers.get()
        speaker = self.speakers.get(name)
        if speaker is None:
            messagebox.showwarning("Velg høyttaler", "Velg en høyttaler først.")
            return
        volume = int(self.vol_slider.get())
        self._set_state("starting")
        self._set_status(f"Kobler til {name}…")

        def start():
            local_ip = sonos_control.local_ip_for(speaker.ip_address)
            url = self.server.url_for(local_ip)
            log.info("Ber %s spille %s", name, self.server.public_url_for(local_ip))
            coordinator = sonos_control.start_stream(speaker, url, volume)
            return coordinator, url

        def on_success(result):
            self.coordinator, self.stream_url = result
            self.active_speaker = speaker
            self.active_name = name
            self.play_started = time.monotonic()
            self.connections_at_start = self.server.connections_total
            self.restarts = 0
            self.contact_lost_since = None
            self.settings["last_speaker"] = name
            self.settings["volume"] = volume
            app_support.save_settings(self.settings)
            self._set_state("playing")
            self._show_playing_status()
            self._schedule_watchdog()

        def on_error(e):
            self._reset_to_idle("Kunne ikke starte avspillingen.")
            messagebox.showerror("Feil", f"Kunne ikke starte avspilling på {name}:\n{e}")

        self.run_bg(start, on_success, on_error)

    def stop_streaming(self):
        if self.state != "playing" or self.coordinator is None:
            return
        coordinator = self.coordinator
        self._cancel_watchdog()
        self._set_state("stopping")
        self._set_status("Stopper…")
        self.run_bg(
            lambda: sonos_control.stop_stream(coordinator),
            on_success=lambda _r: self._reset_to_idle("Avspilling stoppet."),
            on_error=lambda e: self._reset_to_idle(f"Avspilling stoppet (høyttaleren svarte ikke: {e})."),
        )

    def _show_playing_status(self, extra=None):
        text = f"Spiller av på: {self.active_name}"
        if self.audio_problem:
            text += "\nProblem med lydopptaket – prøver igjen…"
        if extra:
            text += f"\n{extra}"
        self._set_status(text)

    # ------------------------------------------------------------------
    # Vakthund: følger med på at Sonos faktisk spiller strømmen vår
    # ------------------------------------------------------------------

    def _schedule_watchdog(self, delay_ms=WATCHDOG_INTERVAL_MS):
        self._cancel_watchdog()
        self.watchdog_id = self.root.after(delay_ms, self._run_watchdog)

    def _on_client_change(self):
        # Mister Sonos strømmen, vil vi sjekke så snart den har hatt tid
        # til å koble til igjen selv, i stedet for å vente på neste runde.
        if self.state == "playing" and self.server.active_clients == 0:
            self._schedule_watchdog(int(sonos_control.STREAM_LOST_AFTER * 1000) + 300)

    def _seconds_without_data(self, now):
        """Hvor lenge Sonos ikke har tatt imot lyd (frakoblet eller hengt)."""
        since = max(self.server.last_data_time or 0.0, self.play_started)
        return now - since

    def _cancel_watchdog(self):
        if self.watchdog_id is not None:
            self.root.after_cancel(self.watchdog_id)
            self.watchdog_id = None

    def _run_watchdog(self):
        self.watchdog_id = None
        if self.state != "playing":
            return
        coordinator = self.coordinator
        token = self.server.token
        self.run_bg(
            lambda: sonos_control.playback_status(coordinator, token),
            on_success=self._on_watchdog_status,
            on_error=self._on_watchdog_error,
        )

    def _on_watchdog_status(self, result):
        if self.state != "playing":
            return
        if self.contact_lost_since is not None:
            log.info("Kontakten med høyttaleren er tilbake")
            self.contact_lost_since = None
        transport_state, is_ours = result
        now = time.monotonic()
        connections = self.server.connections_total - self.connections_at_start
        without_data = self._seconds_without_data(now)
        action = sonos_control.watchdog_action(
            transport_state, is_ours, now - self.play_started, connections, self.restarts, without_data
        )
        if action != "ok":
            log.info(
                "Vakthund: tilstand=%s vår=%s tilkoblinger=%s uten_data=%.1fs -> %s",
                transport_state, is_ours, connections, without_data, action,
            )

        if action == "ok":
            if self.restarts and now - self.last_restart > RESTART_RESET_AFTER:
                self.restarts = 0
            self._show_playing_status()
        elif action == "paused":
            self._show_playing_status("Pauset fra Sonos-appen.")
        elif action == "taken_over":
            self._reset_to_idle(f"Noe annet spilles nå på {self.active_name}. Strømmingen er avsluttet.")
            return
        elif action == "no_connection":
            url = self.stream_url.replace(self.server.token, "…")
            coordinator = self.coordinator
            self._reset_to_idle("Sonos fikk ikke kontakt med PC-en.")
            self.run_bg(lambda: sonos_control.stop_stream(coordinator))
            messagebox.showerror("Ingen lyd til Sonos", FIREWALL_HELP.format(url=url, port=self.server.port))
            return
        elif action == "restart":
            self.restarts += 1
            self.last_restart = now
            self.play_started = now
            self._show_playing_status("Lyden falt ut – kobler til på nytt…")
            coordinator, url = self.coordinator, self.stream_url
            self.run_bg(lambda: coordinator.play_uri(url), on_error=lambda e: log.warning("Gjenstart feilet: %s", e))
        elif action == "failed":
            self._reset_to_idle(
                "Lyden falt ut gjentatte ganger. Sjekk nettverket (Wi-Fi-signal, strømsparing) og start på nytt."
            )
            return

        self._schedule_watchdog()

    def _on_watchdog_error(self, error):
        if self.state != "playing":
            return
        # Korte nettverksbrudd (Wi-Fi som faller ut et øyeblikk) er vanlige.
        # Fortsett å prøve en stund før vi gir opp.
        now = time.monotonic()
        if self.contact_lost_since is None:
            self.contact_lost_since = now
            log.warning("Mistet kontakten med høyttaleren: %s", error)
        if now - self.contact_lost_since >= CONTACT_LOST_GIVE_UP:
            self._reset_to_idle(f"Mistet kontakten med {self.active_name}.")
            messagebox.showerror(
                "Mistet kontakten",
                f"Har ikke fått svar fra høyttaleren på over et minutt:\n{error}\n\n"
                "Sjekk at PC-en og Sonos er på nettverket.",
            )
            return
        self._show_playing_status("Mistet kontakten med høyttaleren – prøver igjen…")
        self._schedule_watchdog()

    # ------------------------------------------------------------------
    # Lydopptak
    # ------------------------------------------------------------------

    def _on_audio_error(self, message):
        self.audio_problem = message
        if self.state == "playing":
            self._show_playing_status()

    def _on_audio_recovered(self):
        self.audio_problem = None
        if self.state == "playing":
            self._show_playing_status()

    # ------------------------------------------------------------------
    # Volum
    # ------------------------------------------------------------------

    def change_volume(self, value):
        self.vol_label.config(text=str(int(float(value))))
        # Endre volum på høyttaleren bare mens vi strømmer, og ikke for
        # hvert eneste steg når skyvebryteren dras.
        if self.state != "playing":
            return
        if self.volume_after_id is not None:
            self.root.after_cancel(self.volume_after_id)
        self.volume_after_id = self.root.after(VOLUME_DEBOUNCE_MS, self._send_volume)

    def _send_volume(self):
        self.volume_after_id = None
        speaker = self.active_speaker
        if speaker is None:
            return
        volume = int(self.vol_slider.get())
        self.settings["volume"] = volume
        self.run_bg(
            lambda: sonos_control.set_volume(speaker, volume),
            on_error=lambda e: self._show_playing_status(f"Kunne ikke endre volum: {e}"),
        )

    # ------------------------------------------------------------------
    # Menyvalg
    # ------------------------------------------------------------------

    def show_about(self):
        messagebox.showinfo(
            "Om programmet",
            f"{APP_NAME} {APP_VERSION}\n\n"
            "Strømmer live systemlyd fra PC-en til Sonos-høyttalere på det lokale nettverket.",
        )

    def show_troubleshooting(self):
        port = self.server.port if self.server_ready else "–"
        device = self.capture.device_name or "(ikke startet ennå)"
        messagebox.showinfo(
            "Feilsøking",
            f"Strømmeserver: port {port}\n"
            f"Lydkilde: {device}\n\n"
            "Hører du ingen lyd?\n"
            + FIREWALL_STEPS.format(port=port)
            + "3. PC og Sonos må være på samme nettverk (ikke gjestenett, slå av VPN).\n"
            "4. Lyden tas fra standard avspillingsenhet.\n\n"
            f"Loggfil: {app_support.data_dir()}",
        )

    def open_log_folder(self):
        path = app_support.data_dir()
        try:
            app_support.open_folder(path)
        except Exception:
            messagebox.showinfo("Loggmappe", str(path))

    # ------------------------------------------------------------------
    # Avslutning
    # ------------------------------------------------------------------

    def close_app(self):
        log.info("Avslutter")
        self._cancel_watchdog()
        if self.coordinator is not None and self.state in ("playing", "starting"):
            coordinator = self.coordinator
            future = self.worker.submit(sonos_control.stop_stream, coordinator)
            try:
                future.result(timeout=3)
            except Exception as e:
                log.warning("Kunne ikke stoppe høyttaleren ved avslutning: %s", e)
        self.settings["volume"] = int(self.vol_slider.get())
        app_support.save_settings(self.settings)
        self.worker.shutdown(wait=False, cancel_futures=True)
        if self.server_ready:
            self.server.stop()
        self.capture.stop(timeout=1)
        self.root.destroy()


def running_in_wsl():
    return sys.platform.startswith("linux") and "microsoft" in platform.release().lower()


def main():
    log_file = app_support.setup_logging()
    log.info("Starter %s %s (logg: %s)", APP_NAME, APP_VERSION, log_file)

    # Må importeres i hovedtråden før Tk startes (COM på Windows).
    soundcard_module = None
    soundcard_error = None
    try:
        soundcard_module = load_soundcard()
    except Exception as e:
        log.exception("Kunne ikke laste lydbiblioteket")
        soundcard_error = e

    settings = app_support.load_settings()
    capture = AudioCapture(soundcard_module=soundcard_module)
    server = StreamServer(capture)
    server_error = None
    try:
        server.start()
    except OSError as e:
        log.exception("Kunne ikke starte strømmeserveren")
        server_error = e

    root = tk.Tk()

    def report_callback_exception(exc_type, exc_value, exc_tb):
        log.error("Uventet feil", exc_info=(exc_type, exc_value, exc_tb))
        messagebox.showerror("Uventet feil", f"{exc_value}\n\nDetaljer er skrevet til loggfilen.")

    root.report_callback_exception = report_callback_exception

    sonos_app = SonosApp(root, server, capture, settings, server_error=server_error)
    if soundcard_error is not None:
        messagebox.showerror("Lydopptak utilgjengelig", f"Kunne ikke laste lydbiblioteket:\n{soundcard_error}")
    if running_in_wsl():
        messagebox.showwarning(
            "Kjører i WSL",
            "Appen kjører i WSL. Herfra kan den ikke ta opp lyden fra Windows, og Sonos "
            "når vanligvis ikke inn til WSL. Start appen i Windows i stedet.",
        )
    root.protocol("WM_DELETE_WINDOW", sonos_app.close_app)
    root.mainloop()


if __name__ == "__main__":
    sys.exit(main())
