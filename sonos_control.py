"""Kommunikasjon med Sonos-høyttalere (via SoCo)."""

import ipaddress
import logging
import socket

import soco
import soco.config

log = logging.getLogger(__name__)

# SoCo venter 20 sekunder som standard. Er en høyttaler borte, er det
# bedre å få en feil raskt.
soco.config.REQUEST_TIMEOUT = 6

DISCOVERY_TIMEOUT = 5

# Vakthund
NO_CONNECTION_TIMEOUT = 12.0  # sek. før vi antar at Sonos ikke når PC-en
STARTUP_GRACE = 5.0           # sek. Sonos får på å komme i gang
STREAM_LOST_AFTER = 5.0       # sek. uten at Sonos tar imot lyd før vi starter på nytt
MAX_RESTARTS = 5              # gjenstarter (uten stabil periode imellom) før vi gir opp


def discover_speakers(timeout=DISCOVERY_TIMEOUT):
    """Finn synlige Sonos-høyttalere, sortert på navn.

    Faller tilbake til et skann av lokalnettet hvis multicast-søket ikke
    finner noe (vanlig på PC-er med VPN, Hyper-V eller WSL-nettverkskort).
    """
    found = soco.discover(timeout=timeout, allow_network_scan=True) or set()
    speakers = list(found)
    speakers.sort(key=lambda sp: sp.player_name.lower())
    return speakers


def speaker_from_ip(ip):
    """Koble til en høyttaler med kjent IP. Kaster ValueError ved ugyldig IP."""
    ip = str(ipaddress.ip_address(ip.strip()))
    speaker = soco.SoCo(ip)
    speaker.player_name  # Sjekker at det faktisk er en Sonos som svarer.
    return speaker


def local_ip_for(target_ip):
    """Finn PC-ens IP-adresse på nettverket som når `target_ip`.

    Med flere nettverkskort (VPN, Hyper-V, WSL, kablet + trådløst) er det
    avgjørende at Sonos får en adresse den faktisk kan nå.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((target_ip, 1400))
        return s.getsockname()[0]


def coordinator_of(speaker):
    """Høyttaleren som styrer avspillingen (viktig når høyttalere er gruppert)."""
    try:
        group = speaker.group
        if group is not None and group.coordinator is not None:
            return group.coordinator
    except Exception as e:
        log.warning("Kunne ikke lese gruppe for %s: %s", speaker.ip_address, e)
    return speaker


def start_stream(speaker, url, volume):
    """Start avspilling av `url`. Returnerer høyttaleren som styrer avspillingen."""
    coordinator = coordinator_of(speaker)
    speaker.volume = int(volume)
    coordinator.play_uri(url)
    return coordinator


def set_volume(speaker, volume):
    speaker.volume = int(volume)


def stop_stream(coordinator):
    coordinator.stop()


def playback_status(coordinator, token):
    """Returner (transporttilstand, om_det_er_vår_strøm)."""
    state = coordinator.get_current_transport_info().get("current_transport_state", "")
    uri = coordinator.get_current_media_info().get("uri", "") or ""
    return state, token in uri


def watchdog_action(state, is_ours, seconds_since_start, connections_total, restarts, seconds_without_data=0.0):
    """Bestem hva vi skal gjøre ut fra Sonos sin tilstand.

    Returnerer en av:
      "ok"            – alt er i orden
      "taken_over"    – noe annet spilles nå på høyttaleren
      "paused"        – pauset fra Sonos-appen
      "no_connection" – Sonos har aldri hentet lyden (brannmur/nettverk)
      "restart"       – avspillingen stoppet, eller Sonos henter ikke lenger
                        lyden (f.eks. etter et nettverksbrudd); prøv igjen
      "failed"        – stoppet gjentatte ganger, gi opp
    """
    if seconds_since_start < STARTUP_GRACE:
        return "ok"
    if not is_ours:
        return "taken_over"
    if connections_total == 0 and (state == "STOPPED" or seconds_since_start >= NO_CONNECTION_TIMEOUT):
        return "no_connection"
    if state == "PAUSED_PLAYBACK":
        return "paused"
    # Sonos kan bli stående i PLAYING/TRANSITIONING etter et nettverksbrudd
    # uten å hente lyd. Derfor ser vi også på om lyden faktisk blir hentet.
    stream_lost = connections_total > 0 and seconds_without_data >= STREAM_LOST_AFTER
    if state == "STOPPED" or stream_lost:
        return "restart" if restarts < MAX_RESTARTS else "failed"
    return "ok"
