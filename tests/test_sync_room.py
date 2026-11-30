"""Unit tests for authoritative jam sync room state."""
import time
import unittest

from sync_room import (
    PlaybackState,
    RoomStore,
    estimate_offset,
    validate_message,
    validate_username,
    wall_ms,
)


class SyncRoomTests(unittest.TestCase):
    def setUp(self):
        self.store = RoomStore()

    def test_create_room_has_code_and_invite(self):
        room = self.store.create("HostName", room_name="Friday")
        self.assertEqual(len(room.code), 6)
        self.assertTrue(room.invite_token)
        self.assertEqual(room.name, "Friday")
        self.assertEqual(self.store.get_by_code(room.code).room_id, room.room_id)

    def test_expected_position_while_playing(self):
        pb = PlaybackState(playing=True, ref_position_sec=10.0, ref_server_ms=wall_ms() - 2000, playback_rate=1.0)
        pos = pb.expected_position()
        self.assertGreaterEqual(pos, 11.8)
        self.assertLessEqual(pos, 12.3)

    def test_expected_position_paused(self):
        pb = PlaybackState(playing=False, ref_position_sec=42.5, ref_server_ms=wall_ms() - 5000)
        self.assertEqual(pb.expected_position(), 42.5)

    def test_sequence_monotonic(self):
        room = self.store.create("HostName")
        a = room.set_track({"id": "yt_abc", "source": "youtube"}, True, 0)
        b = room.apply_seek(12.0)
        self.assertGreater(b["sequence"], a["sequence"])
        self.assertGreater(b["version"], a["version"])

    def test_permissions(self):
        room = self.store.create("HostName", control_mode="host_only", queue_mode="host_only")
        guest_id = "guest1"
        from sync_room import Participant
        room.participants[guest_id] = Participant(guest_id, "Guest", "guest")
        self.assertTrue(room.can_control_playback(room.host_id))
        self.assertFalse(room.can_control_playback(guest_id))
        room.control_mode = "collaborative"
        self.assertTrue(room.can_control_playback(guest_id))

    def test_queue_bounds(self):
        room = self.store.create("HostName")
        room.queue = [{"id": f"t{i}"} for i in range(5)]
        self.assertEqual(room.next_track_from_queue()["id"], "t0")
        room.set_track({"id": "t2"}, True, 0)
        self.assertEqual(room.next_track_from_queue()["id"], "t3")

    def test_consume_finished_track_removes_when_repeat_off(self):
        room = self.store.create("HostName")
        room.repeat = "off"
        room.queue = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        room.set_track({"id": "a"}, True, 0)
        nxt = room.consume_finished_track()
        self.assertEqual(nxt["id"], "b")
        self.assertEqual([t["id"] for t in room.queue], ["b", "c"])
        self.assertGreaterEqual(room.playback.queue_version, 1)

    def test_consume_finished_keeps_track_on_repeat_one(self):
        room = self.store.create("HostName")
        room.repeat = "one"
        room.queue = [{"id": "a"}, {"id": "b"}]
        room.set_track({"id": "a"}, True, 0)
        nxt = room.consume_finished_track()
        self.assertEqual(nxt["id"], "a")
        self.assertEqual([t["id"] for t in room.queue], ["a", "b"])

    def test_clock_offset_estimation(self):
        # Server 50 ms ahead, 50 ms one-way delay each direction
        t0, t1, t2, t3 = 1000.0, 1100.0, 1100.0, 1100.0
        offset, rtt = estimate_offset(t0, t1, t2, t3)
        self.assertAlmostEqual(rtt, 100.0, places=5)
        self.assertAlmostEqual(offset, 50.0, places=5)

    def test_username_validation(self):
        self.assertTrue(validate_username("Alex"))
        self.assertFalse(validate_username("ab"))
        self.assertFalse(validate_username("bad!name"))
        self.assertTrue(validate_message("hello"))
        self.assertFalse(validate_message(""))

    def test_schedule_window_bounded(self):
        room = self.store.create("HostName")
        from sync_room import Participant
        room.participants["g"] = Participant("g", "G", "guest", rtt_ms=40)
        when = room.compute_schedule_ms()
        self.assertGreater(when, wall_ms())
        self.assertLess(when, wall_ms() + 2500)

    def test_cleanup_empty(self):
        room = self.store.create("HostName")
        room.participants[room.host_id].connected = False
        room.last_activity_ms = 0
        expired = self.store.cleanup_expired()
        self.assertIn(room.room_id, expired)


if __name__ == "__main__":
    unittest.main()
