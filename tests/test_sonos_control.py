import unittest
from unittest.mock import MagicMock, patch

import sonos_control
from sonos_control import watchdog_action


class WatchdogTests(unittest.TestCase):
    def test_grace_period(self):
        self.assertEqual(watchdog_action("STOPPED", False, 1, 0, 0), "ok")

    def test_playing_is_ok(self):
        self.assertEqual(watchdog_action("PLAYING", True, 30, 1, 0), "ok")

    def test_other_source_took_over(self):
        self.assertEqual(watchdog_action("PLAYING", False, 30, 1, 0), "taken_over")

    def test_never_connected_points_to_firewall(self):
        self.assertEqual(watchdog_action("TRANSITIONING", True, 15, 0, 0), "no_connection")
        self.assertEqual(watchdog_action("STOPPED", True, 6, 0, 0), "no_connection")

    def test_paused_from_sonos_app(self):
        self.assertEqual(watchdog_action("PAUSED_PLAYBACK", True, 30, 1, 0), "paused")

    def test_sonos_stuck_in_playing_without_fetching_audio_restarts(self):
        # Etter et nettverksbrudd kan Sonos si PLAYING uten å hente lyd.
        self.assertEqual(watchdog_action("PLAYING", True, 60, 1, 0, seconds_without_data=6), "restart")
        self.assertEqual(watchdog_action("TRANSITIONING", True, 60, 1, 0, seconds_without_data=6), "restart")
        self.assertEqual(watchdog_action("PLAYING", True, 60, 1, 0, seconds_without_data=1), "ok")

    def test_missing_data_before_first_connection_is_reported_as_no_connection(self):
        self.assertEqual(watchdog_action("TRANSITIONING", True, 7, 0, 0, seconds_without_data=7), "ok")
        self.assertEqual(watchdog_action("TRANSITIONING", True, 13, 0, 0, seconds_without_data=13), "no_connection")

    def test_paused_does_not_restart_even_without_data(self):
        self.assertEqual(watchdog_action("PAUSED_PLAYBACK", True, 60, 1, 0, seconds_without_data=30), "paused")

    def test_unexpected_stop_restarts_then_gives_up(self):
        self.assertEqual(watchdog_action("STOPPED", True, 30, 1, 0), "restart")
        self.assertEqual(watchdog_action("STOPPED", True, 30, 1, sonos_control.MAX_RESTARTS), "failed")


class ControlTests(unittest.TestCase):
    def test_start_stream_plays_on_group_coordinator(self):
        speaker = MagicMock()
        coordinator = MagicMock()
        speaker.group.coordinator = coordinator
        result = sonos_control.start_stream(speaker, "http://pc/stream.wav", 35)
        self.assertIs(result, coordinator)
        coordinator.play_uri.assert_called_once_with("http://pc/stream.wav")
        self.assertEqual(speaker.volume, 35)

    def test_coordinator_falls_back_to_speaker(self):
        speaker = MagicMock()
        type(speaker).group = property(lambda self: (_ for _ in ()).throw(OSError("timeout")))
        self.assertIs(sonos_control.coordinator_of(speaker), speaker)

    def test_playback_status_matches_token_in_transport_uri(self):
        coordinator = MagicMock()
        coordinator.get_current_transport_info.return_value = {"current_transport_state": "PLAYING"}
        coordinator.get_current_media_info.return_value = {"uri": "http://pc:5000/TOKEN/stream.wav"}
        self.assertEqual(sonos_control.playback_status(coordinator, "TOKEN"), ("PLAYING", True))
        self.assertEqual(sonos_control.playback_status(coordinator, "OTHER"), ("PLAYING", False))

    def test_local_ip_for_loopback_target(self):
        self.assertEqual(sonos_control.local_ip_for("127.0.0.1"), "127.0.0.1")

    def test_speaker_from_ip_rejects_invalid_address(self):
        with self.assertRaises(ValueError):
            sonos_control.speaker_from_ip("ikke-en-ip")

    def test_discover_uses_network_scan_fallback_and_sorts(self):
        b, a = MagicMock(player_name="stue"), MagicMock(player_name="Kontor")
        with patch.object(sonos_control.soco, "discover", return_value={b, a}) as discover:
            self.assertEqual(sonos_control.discover_speakers(), [a, b])
        self.assertTrue(discover.call_args.kwargs["allow_network_scan"])

    def test_discover_handles_none(self):
        with patch.object(sonos_control.soco, "discover", return_value=None):
            self.assertEqual(sonos_control.discover_speakers(), [])


if __name__ == "__main__":
    unittest.main()
