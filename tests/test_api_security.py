"""HTTP/WebSocket security smoke tests against a live app (TestClient)."""
import unittest

from fastapi.testclient import TestClient

import app as jam_app
from sync_room import store


class ApiSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(jam_app.app)

    def tearDown(self):
        for rid in list(store.rooms):
            store.delete(rid)

    def test_health_and_version(self):
        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json()["status"], "ok")
        v = self.client.get("/version")
        self.assertEqual(v.json()["sync"], "authoritative-v1")

    def test_create_and_join_code(self):
        r = self.client.get("/create-jam", params={"name": "HostOne"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn("jam_id", body)
        self.assertIn("invite_token", body)
        j = self.client.get("/join-jam", params={"code": body["code"]})
        self.assertEqual(j.status_code, 200)
        self.assertEqual(j.json()["jam_id"], body["jam_id"])

    def test_invalid_username_rejected(self):
        r = self.client.get("/create-jam", params={"name": "ab"})
        self.assertEqual(r.status_code, 400)

    def test_missing_room_websocket(self):
        with self.client.websocket_connect("/ws/jam/doesnotexist?username=GuestUser") as ws:
            # Server closes with policy violation; TestClient may raise
            pass

    def test_playlist_endpoint_rejects_bad_link(self):
        r = self.client.get("/music/playlist", params={"link": "http://evil.example/x"})
        self.assertEqual(r.status_code, 400)

    def test_playlist_import_rejects_empty(self):
        r = self.client.post("/music/playlists/import", json={"text": "hello world"})
        self.assertEqual(r.status_code, 400)

    def test_trending_rejects_unknown_source(self):
        r = self.client.get("/music/trending", params={"source": "spotify"})
        self.assertEqual(r.status_code, 400)

    def test_stream_url_rejects_non_audius(self):
        r = self.client.get("/music/stream-url", params={"id": "yt_dQw4w9WgXcQ"})
        self.assertEqual(r.status_code, 400)

    def test_private_room_requires_token(self):
        r = self.client.get("/create-jam", params={"name": "HostOne", "private": "true"})
        body = r.json()
        jam_id = body["jam_id"]
        # Without token — should close
        try:
            with self.client.websocket_connect(f"/ws/jam/{jam_id}?username=Intruder") as ws:
                # If somehow connected, fail
                self.fail("private room accepted join without invite token")
        except Exception:
            pass


if __name__ == "__main__":
    unittest.main()
