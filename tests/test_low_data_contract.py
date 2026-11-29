"""Contract checks for low-data / storage / sync honesty surfaces."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class LowDataContractTests(unittest.TestCase):
    def test_player_exposes_bandwidth_modes(self):
        js = (ROOT / "web" / "player.js").read_text(encoding="utf-8")
        for needle in ("connectionMode", "jam-lite", "jam-full", "YouTube best-effort", "refreshStorageInfo"):
            self.assertIn(needle, js)

    def test_settings_markup(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("data-mode-select", html)
        self.assertIn("low-data-toggle", html)
        self.assertIn("storage_cache.js", html)
        self.assertIn("sync-capability-note", html)

    def test_storage_cache_bounds(self):
        js = (ROOT / "web" / "storage_cache.js").read_text(encoding="utf-8")
        self.assertIn("10 * 1024 * 1024", js)
        self.assertIn("4 * 1024 * 1024", js)
        self.assertIn("evictLru", js)
        self.assertIn("putPlaylist", js)
        self.assertIn("putStreamUrl", js)

    def test_architecture_doc(self):
        doc = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertIn("Jam-lite", doc)
        self.assertIn("honest", doc.lower())


if __name__ == "__main__":
    unittest.main()
