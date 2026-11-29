"""Catalog helpers for free public providers (no local music DB)."""
import unittest
from unittest.mock import patch

import music_catalog


class MusicCatalogTests(unittest.TestCase):
    def test_audius_tracks_skips_gated(self):
        items = [
            {
                "id": "abc123",
                "title": "Open",
                "user": {"name": "Artist"},
                "duration": 120,
                "is_streamable": True,
                "artwork": {"150x150": "https://example.com/a.jpg"},
            },
            {
                "id": "secret1",
                "title": "Gated",
                "is_streamable": False,
            },
            {
                "id": "bad!",
                "title": "Bad id",
                "is_streamable": True,
            },
        ]
        out = list(music_catalog.audius_tracks(items))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "audius_abc123")
        self.assertEqual(out[0]["source"], "audius")

    def test_trending_uses_audius_endpoint(self):
        payload = [
            {
                "id": "trk1",
                "title": "Hit",
                "user": {"name": "DJ"},
                "duration": 90,
                "is_streamable": True,
                "artwork": {},
            }
        ]
        with patch.object(music_catalog, "audius", return_value=payload) as mocked:
            results = music_catalog.trending(8)
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.args[0], "tracks/trending")
        self.assertEqual(results[0]["id"], "audius_trk1")

    def test_discover_defaults_to_telugu(self):
        sample = [{
            "id": "audius_te1",
            "source": "audius",
            "title": "Telugu Song",
            "artist": "Artist",
            "duration": 100,
            "thumbnail": None,
        }]
        with patch.object(music_catalog, "search", return_value=sample) as mocked:
            label, results = music_catalog.discover("te", 6)
        self.assertEqual(label, "Telugu picks")
        self.assertEqual(results[0]["id"], "audius_te1")
        self.assertTrue(mocked.call_args_list[0].args[1].lower().startswith("telugu"))
        # Fast path: first query alone should be enough (no parallel extras).
        self.assertEqual(mocked.call_count, 1)

    def test_audius_stream_api_url(self):
        url = music_catalog.audius_stream_api_url("abc123")
        self.assertIn("/tracks/abc123/stream", url)
        self.assertIn("app_name=JamSync", url)

    def test_archive_item_tracks_builds_https_mp3(self):
        tracks = music_catalog.archive_item_tracks(
            "alaakaa-loova",
            meta={"title": "Alaakaa Loova", "creator": "Unknown"},
            files=[{"name": "Alaakaa Loova.mp3", "format": "VBR MP3", "length": "180"}],
            limit=3,
        )
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0]["source"], "archive")
        self.assertTrue(tracks[0]["audio_url"].startswith("https://archive.org/download/alaakaa-loova/"))

    def test_jamendo_requires_jamendo_host(self):
        items = [{
            "id": "99",
            "name": "Song",
            "artist_name": "Band",
            "duration": 10,
            "audio": "https://evil.example/x.mp3",
        }]
        self.assertEqual(list(music_catalog.jamendo_tracks(items)), [])

    def test_extract_multiple_youtube_playlist_links(self):
        text = """
        https://www.youtube.com/playlist?list=PLabc1234567890xyz
        https://music.youtube.com/playlist?list=PLdef9876543210xyz
        PLabc1234567890xyz
        not-a-playlist
        """
        refs = music_catalog.extract_playlist_links(text, limit=8)
        self.assertEqual(len(refs), 2)
        self.assertTrue(all(r["source"] == "youtube" for r in refs))

    def test_parse_bare_youtube_playlist_id(self):
        source, identifier = music_catalog.parse_playlist_link("PLabcDEF1234567890")
        self.assertEqual(source, "youtube")
        self.assertEqual(identifier, "PLabcDEF1234567890")


if __name__ == "__main__":
    unittest.main()
