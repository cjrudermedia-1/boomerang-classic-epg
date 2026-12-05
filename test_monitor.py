import unittest
from datetime import datetime, timezone
from unittest.mock import patch
import monitor

class MonitorTests(unittest.TestCase):
    def test_discovery(self):
        html = '<rum-card video-title="Boomerang Classic 24/7" creator-name="Jpuffle5" url="/vnew-boomerang-classic-247.html?x=1"></rum-card><rum-card video-title="Other stream" url="/vno-other.html"></rum-card>'
        self.assertEqual(monitor.discover_pages(html), ["https://rumble.com/vnew-boomerang-classic-247.html"])
    def test_embed(self):
        self.assertEqual(monitor.embed_id('<link type="application/json+oembed" href="https://rumble.com/api/Media/oembed.json?url=https%3A%2F%2Frumble.com%2Fembed%2Fvnew%2F">'), "vnew")
    def test_live_master(self):
        master, variants = monitor.canonical_master("https://rumble.com/live-hls-dvr/new/playlist.m3u8", "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nchild.m3u8\n")
        self.assertIn("https://rumble.com/live-hls-dvr/new/child.m3u8", master)
        self.assertEqual(len(variants), 1)
    def test_reject_ended_and_untrusted(self):
        for body in ["#EXTM3U\n#EXT-X-ENDLIST", "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://example.com/x"]:
            with self.assertRaises(ValueError):
                monitor.canonical_master("https://rumble.com/live.m3u8", body)
    def test_discovery_replacement(self):
        with patch.object(monitor, "fetch", return_value='<a href="/vnew-boomerang-classic-247.html">Boomerang Classic 24/7</a>'), patch.object(monitor, "resolve", return_value=("master", {"page":"new"})) as resolve:
            self.assertEqual(monitor.discover({"page": monitor.SEED})[1]["page"], "new")
            resolve.assert_called_once_with("https://rumble.com/vnew-boomerang-classic-247.html")
    def test_guide_reject_stale(self):
        xml = b'<tv><channel id="boomerang-classic-jpuffle5"/><programme channel="boomerang-classic-jpuffle5" start="20260101000000 +0000" stop="20260101010000 +0000"><title>Show</title></programme></tv>'
        with self.assertRaises(ValueError):
            monitor.guide_coverage(xml, datetime(2026, 12, 5, tzinfo=timezone.utc))
    def test_versioned_guide_stable_stream(self):
        a, b = monitor.make_playlist(b"one"), monitor.make_playlist(b"two")
        self.assertNotEqual(a.splitlines()[0], b.splitlines()[0])
        self.assertEqual(a.splitlines()[-1], b.splitlines()[-1])

    def test_discovery_continues_after_invalid_listing_candidate(self):
        first = '<a href="/vold-boomerang-classic-247.html">Boomerang Classic 24/7</a>'
        second = '<a href="/vnew-boomerang-classic-247.html">Boomerang Classic 24/7</a>'
        with patch.object(monitor, "fetch", side_effect=[first, second]), patch.object(monitor, "resolve", side_effect=[ValueError("not live"), ("master", {"page": "new"})]) as resolve:
            self.assertEqual(monitor.discover({})[1]["page"], "new")
            self.assertEqual(resolve.call_count, 2)

    def test_discovery_preserves_listing_errors(self):
        with patch.object(monitor, "fetch", side_effect=RuntimeError("403 Forbidden")), patch.object(monitor, "resolve", side_effect=RuntimeError("403 Forbidden")):
            with self.assertRaisesRegex(RuntimeError, "livestreams: 403 Forbidden"):
                monitor.discover({})

    def test_media_edge_includes_segment_durations(self):
        body = "#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-12-05T21:00:00Z\n#EXTINF:4.5,\na.ts\n#EXTINF:2,\nb.ts\n"
        self.assertEqual(monitor.media_edge(body), datetime(2026, 12, 5, 21, 0, 6, 500000, tzinfo=timezone.utc))

    def test_media_edge_requires_timestamp(self):
        with self.assertRaises(ValueError):
            monitor.media_edge("#EXTM3U\n#EXTINF:2,\na.ts")

if __name__ == "__main__":
    unittest.main()
