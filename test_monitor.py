import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch
import monitor
import guide_status

class MonitorTests(unittest.TestCase):
    def test_web_fallback_separate_from_iptv(self):
        import pages
        old = "https://rumble.com/vold-boomerang-classic-247.html"
        failed = pages.render({"page":old}, {"playback_status":"failed"})
        self.assertIn(monitor.SEED, failed)
        self.assertIn("Unverified", failed)
        self.assertNotIn(old, failed)
        self.assertIn(old, pages.render({"page":old}, {"playback_status":"validated"}))
        self.assertNotIn("bad.test", pages.render({"page":"https://bad.test/vold-x.html"}, {"playback_status":"validated"}))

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
    def test_partial_current_guide_accepted(self):
        xml = b'<tv><channel id="boomerang-classic-jpuffle5"/><programme channel="boomerang-classic-jpuffle5" start="20261205120000 +0000" stop="20261205123000 +0000"><title>Show</title></programme></tv>'
        at = datetime(2026, 12, 5, 12, 15, tzinfo=timezone.utc)
        self.assertEqual(monitor.guide_coverage(xml, at), datetime(2026, 12, 5, 12, 30, tzinfo=timezone.utc))

    def test_future_guide_structurally_valid(self):
        xml = b'<tv><channel id="boomerang-classic-jpuffle5"/><programme channel="boomerang-classic-jpuffle5" start="20261205120000 +0000" stop="20261205123000 +0000"><title>Show</title></programme></tv>'
        self.assertEqual(len(monitor.guide_spans(xml)), 1)
        with self.assertRaisesRegex(ValueError, "does not cover current time"):
            monitor.guide_coverage(xml, datetime(2026, 12, 5, 11, 0, tzinfo=timezone.utc))

    def test_merge_future_and_previous_current(self):
        at = datetime(2026, 12, 5, 12, 15, tzinfo=timezone.utc)
        def xml(start, stop, title):
            return (f'<tv><channel id="{monitor.ID}"/><programme channel="{monitor.ID}" '
                    f'start="{start} +0000" stop="{stop} +0000"><title>{title}</title></programme></tv>').encode()
        old = xml("20261205120000", "20261205123000", "Current")
        new = xml("20261205130000", "20261205133000", "Future")
        merged = monitor.merge_verified_guide(new, old, at)
        self.assertEqual(len(monitor.guide_spans(merged)), 2)
        self.assertIn(b"Current", merged)
        self.assertIn(b"Future", merged)
        self.assertEqual(monitor.merge_verified_guide(new, None, at), new)
        revised = xml("20261205120000", "20261205123000", "Corrected")
        self.assertNotIn(b"Current", monitor.merge_verified_guide(revised, old, at))

    def test_invalid_clock_values(self):
        for value in ("0:00 AM", "13:00 PM", "12:60 AM"):
            self.assertIsNone(monitor.build_epg.parse_time_to_24_hour(value))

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
            with patch("builtins.print"), self.assertRaisesRegex(RuntimeError, "livestreams: 403 Forbidden"):
                monitor.discover({})

    def test_media_edge_includes_segment_durations(self):
        body = "#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-12-05T21:00:00Z\n#EXTINF:4.5,\na.ts\n#EXTINF:2,\nb.ts\n"
        self.assertEqual(monitor.media_edge(body), datetime(2026, 12, 5, 21, 0, 6, 500000, tzinfo=timezone.utc))

    def test_media_edge_requires_timestamp(self):
        with self.assertRaises(ValueError):
            monitor.media_edge("#EXTM3U\n#EXTINF:2,\na.ts")

    def test_saved_rumble_card_shape(self):
        # Minimal public fields from the 2026-12-05 browser snapshot.
        html = ('<rum-card-video creator-name="Jpuffle5" '
                'video-title="Boomerang Classic 24/7" video-id="451950694" '
                'video-eid="MxhHnFntu4c" creator-live="" duration="0" '
                'url="https://rumble.com/v7j98bg-boomerang-classic-247.html?e9s=src_v1_upp_l">'
                '7 LIVE Boomerang Classic 24/7</rum-card-video>')
        self.assertEqual(monitor.discover_pages(html), ["https://rumble.com/v7j98bg-boomerang-classic-247.html"])

    def test_rss_links(self):
        rss = '<rss><channel><item><link>https://rumble.com/vnew-boomerang-classic-247.html?x=1</link></item><item><link>https://other.invalid/vx-boomerang-classic-247.html</link></item></channel></rss>'
        self.assertEqual(monitor.discover_pages(rss), ["https://rumble.com/vnew-boomerang-classic-247.html"])

    def test_embed_hint_attached_when_listing_includes_current_page(self):
        with patch.object(monitor, "fetch", return_value=f'<a href="{monitor.SEED}">Live</a>'), patch.object(monitor, "resolve", return_value=("master", {})) as resolve:
            monitor.discover({"page":"old", "embed":"vold"})
            resolve.assert_called_once_with(monitor.SEED, monitor.SEED_EMBED)

    def test_hint_still_requires_live_metadata(self):
        with patch.object(monitor, "fetch", side_effect=[RuntimeError("offline"), json.dumps({"title":"Boomerang Classic", "author":{"name":"Jpuffle5"}, "live":0})]):
            with self.assertRaisesRegex(ValueError, "not live"):
                monitor.resolve(monitor.SEED, monitor.SEED_EMBED)

    def test_preserves_seed_when_many_old_listings(self):
        html = "".join(f'<a href="/v{i}-boomerang-classic.html">Live</a>' for i in range(14))
        with patch.object(monitor, "fetch", return_value=html), patch.object(monitor, "resolve", side_effect=[ValueError()] * 10 + [("ok", {})]) as resolve:
            self.assertEqual(monitor.discover({})[0], "ok")
            resolve.assert_called_with(monitor.SEED, monitor.SEED_EMBED)

    def public_page(self):
        return f"""<link rel="canonical" href="{monitor.SEED}">
        <a rel="author" href="/user/Jpuffle5?src=watch">Jpuffle5</a>
        <script type="application/ld+json">[{{"@type":"VideoObject",
        "url":"{monitor.SEED}","name":"Boomerang Classic 24/7",
        "embedUrl":"https://rumble.com/embed/{monitor.SEED_EMBED}/"}}]</script>
        <img src="https://a.ads.rmbl.ws/t?cveid=AbCdEf01234&amp;content_live=1&amp;content_artist=Jpuffle5&amp;content_title=Boomerang%20Classic">"""

    def test_watch_page_with_unavailable_player_metadata(self):
        with patch.object(monitor, "fetch", side_effect=[self.public_page(), monitor.requests.HTTPError("403")]), \
                patch.object(monitor, "playable_master", return_value="validated") as check:
            master, state = monitor.resolve(monitor.SEED)
            check.assert_called_once_with("https://rumble.com/live-hls-dvr/AbCdEf01234/playlist.m3u8")
            self.assertEqual(master, "validated")
            self.assertEqual(state["embed"], monitor.SEED_EMBED)

    def test_no_ambiguous_or_unrelated_broadcasts(self):
        page = self.public_page()
        for old, new in [("/user/Jpuffle5", "/user/Other"), ("content_live=1", "content_live=0"),
                         ("content_artist=Jpuffle5", "content_artist=Other"), ("AbCdEf01234", "../bad"),
                         (monitor.SEED, "https://rumble.com/vno.html"), ("Classic 24/7", "Other"),
                         (monitor.SEED_EMBED, "vbad"), ("a.ads.rmbl.ws", "example.org")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                monitor.page_master(monitor.SEED, monitor.SEED_EMBED, page.replace(old, new))
        with self.assertRaises(ValueError):
            monitor.page_master(monitor.SEED, monitor.SEED_EMBED, page + page.replace("AbCdEf01234", "AbCdEf01235"))

    def test_player_offline_overrides_watch_page(self):
        offline = {"title":"Boomerang Classic", "author":{"name":"Jpuffle5"}, "live":0}
        with patch.object(monitor, "fetch", side_effect=[self.public_page(), json.dumps(offline)]), \
                self.assertRaisesRegex(ValueError, "not live"):
            monitor.resolve(monitor.SEED)

    def test_saved_master_rotation_requires_decode(self):
        state = {"rumble_hls":"https://rumble.com/live-hls-dvr/AbCdEf01234/playlist.m3u8"}
        new = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1000\nhttps://cdn.rumble.cloud/current.m3u8\n"
        with tempfile.TemporaryDirectory() as folder, patch.object(monitor, "MASTER", Path(folder)/"live.m3u8"), \
                patch.object(monitor, "fetch", return_value=new), patch.object(monitor, "validate_media") as check:
            monitor.MASTER.write_text("prior")
            check.side_effect = ValueError("no frames")
            with self.assertRaisesRegex(ValueError, "no frames"):
                monitor.recheck_saved(state)
            self.assertEqual(monitor.MASTER.read_text(), "prior")
            check.side_effect = None
            monitor.recheck_saved(state)
            self.assertEqual(monitor.MASTER.read_text(), new)

    def run_blocked_discovery(self, playback_error=None, guide_error=None):
        at = datetime(2026, 12, 5, 21, 55, tzinfo=timezone.utc)
        master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://rumble.com/child.m3u8\n"
        state = {"page": monitor.SEED, "embed": "known",
                 "rumble_hls": "https://rumble.com/master.m3u8",
                 "guide_updated": at.isoformat()}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = {"STATE": root / "state.json", "MASTER": root / "live.m3u8",
                     "GUIDE": root / "epg.xml", "PLAYLIST": root / "playlist.m3u"}
            paths["STATE"].write_text(json.dumps(state))
            paths["MASTER"].write_text(master)
            paths["GUIDE"].write_bytes(b"existing guide")
            errors = root / "monitor-errors.txt"
            real_path = Path
            with patch.multiple(monitor, **paths), patch.object(monitor, "now", return_value=at), patch.object(monitor, "discover", side_effect=RuntimeError("403 Forbidden")), patch.object(monitor, "validate_media", side_effect=playback_error), patch.object(monitor, "guide_coverage", side_effect=guide_error, return_value=at), patch.object(monitor.build_epg, "build_epg", side_effect=RuntimeError("refresh failed")), patch.object(monitor, "Path", side_effect=lambda p: errors if p == "monitor-errors.txt" else real_path(p)) as mock_path, patch.dict(monitor.os.environ, {"GITHUB_STEP_SUMMARY": str(root / "summary.md")}):
                mock_path.cwd.side_effect = real_path.cwd
                with patch("builtins.print"):
                    monitor.main()
            self.assertEqual(paths["MASTER"].read_text(), master)
            updated = json.loads(paths["STATE"].read_text())
            self.assertEqual({key: updated[key] for key in state}, state)
            status = json.loads((root / "stream-status.json").read_text())
            self.assertEqual(status["checked_at"], at.isoformat())
            self.assertEqual(status["playback_status"], "failed" if playback_error else "validated (last known source)")
            self.assertNotIn("rumble_hls", status)
            return errors.read_text(), (root / "summary.md").read_text()

    def test_blocked_discovery_with_working_playback_is_warning(self):
        errors, summary = self.run_blocked_discovery()
        self.assertEqual(errors, "")
        self.assertIn("403 Forbidden", summary)
        self.assertIn("Playback: validated (last known source)", summary)
        self.assertIn("Degraded discovery", summary)

    def test_blocked_discovery_with_failed_playback_is_error(self):
        errors, summary = self.run_blocked_discovery(ValueError("offline"))
        self.assertIn("Stream discovery", errors)
        self.assertIn("Last known HLS", errors)
        self.assertIn("Playback: failed", summary)

    def test_stale_guide_remains_error_even_when_playback_works(self):
        errors, summary = self.run_blocked_discovery(guide_error=ValueError("stale"))
        self.assertIn("Published EPG: stale", errors)
        self.assertIn("XMLTV: failed", summary)

class RolloverTests(unittest.TestCase):
    def row(self, number=2):
        eid = f"Stream{number:05d}"
        return {"object_type": "video", "title": "Boomerang Classic 24/7",
                "url": f"https://rumble.com/vnext{number}-boomerang-classic-live.html",
                "by": {"name": "Jpuffle5", "type": "user", "eid": monitor.CREATOR_EID,
                       "url": monitor.PROFILE},
                "eid": eid, "visibility": "public", "live": True, "live_placeholder": False,
                "livestream_status": 2, "live_streamed_on": f"2026-01-0{number}T12:00:00Z",
                "videos": [{"type":"hls", "url":f"https://rumble.com/live-hls-dvr/{eid}/playlist.m3u8"}]}

    def grid(self, *items):
        return ('<rum-videos-grid><script type="application/json">'
                + json.dumps({"items":items}) + '</script></rum-videos-grid>')

    def test_newest_verified_item_wins_and_preserves_guide(self):
        from contextlib import chdir
        old, new = self.row(1), self.row(2)
        state = {"page":old["url"],"embed":"vprevious","rumble_hls":old["videos"][0]["url"],
                 "guide_updated":"2026-01-01T00:00:00+00:00"}
        with tempfile.TemporaryDirectory() as temp, chdir(temp), patch.dict(monitor.os.environ,
                {"GITHUB_EVENT_NAME":"push","GITHUB_STEP_SUMMARY":"summary"}), \
                patch.object(monitor,"fetch",return_value=self.grid(old,new)), \
                patch.object(monitor,"playable_master",return_value="checked master") as check, \
                patch.object(monitor,"resolve",side_effect=AssertionError("must not need embed metadata")), \
                patch("builtins.print"):
            monitor.STATE.write_text(json.dumps(state))
            monitor.MASTER.write_text("old")
            monitor.main(stream_only=True)
            current=json.loads(monitor.STATE.read_text())
            check.assert_called_once_with(new["videos"][0]["url"])
            self.assertEqual(current["page"],new["url"])
            self.assertIsNone(current["embed"])
            self.assertEqual(current["guide_updated"],state["guide_updated"])
            self.assertEqual(current["rumble_hls"],new["videos"][0]["url"])
            self.assertEqual(monitor.MASTER.read_text(),"checked master")
            self.assertEqual(json.loads(Path("stream-status.json").read_text())["playback_status"],"validated")
            self.assertEqual(Path("monitor-errors.txt").read_text(),"")

    def test_failed_replacement_retains_working_feed(self):
        new, old = self.row(), self.row(1)
        with patch.object(monitor,"fetch",return_value=self.grid(new,old)), \
                patch.object(monitor,"playable_master",side_effect=[ValueError("frozen"),"working"]), \
                patch("builtins.print"):
            master, chosen = monitor.discover({"page":old["url"],"embed":"vprevious"})
            self.assertEqual((master,chosen["page"],chosen["embed"]),("working",old["url"],"vprevious"))

    def test_grid_rejects_invalid_items(self):
        good=self.row()
        for changes in ({"by":dict(good["by"],eid="impostor")},{"by":dict(good["by"],url="https://example.org")},
                        {"title":"Boomerang Classic highlights"},{"live":False},{"livestream_status":1},
                        {"visibility":"private"},{"live_placeholder":True},{"is_age_restricted":True},
                        {"eid":"NotTheSame1"},{"url":"https://example.org/v1-video.html"},
                        {"live_streamed_on":"not a date"},{"videos":[{"url":"https://example.org/bad","type":"hls"}]}):
            with self.subTest(changes=changes):
                self.assertFalse(monitor.live_grid(self.grid(dict(good,**changes))))
        self.assertEqual(len(monitor.live_grid(self.grid(None,{},good,good))),1)

    def test_rss_cannot_supply_direct_master(self):
        with patch.object(monitor,"fetch",side_effect=[ValueError(),ValueError(),self.grid(self.row())]), \
                patch.object(monitor,"resolve",side_effect=ValueError()), \
                patch.object(monitor,"playable_master") as check, patch("builtins.print"):
            with self.assertRaises(RuntimeError):
                monitor.discover({})
            check.assert_not_called()

    def test_recent_but_stalled_media_rejected(self):
        sample=(monitor.now(),"same.ts")
        with patch.object(monitor,"live_sample",return_value=sample), patch.object(monitor.time,"sleep"), \
                patch.object(monitor.subprocess,"run") as probe:
            probe.return_value.returncode=0
            probe.return_value.stdout="frame=42"
            with self.assertRaisesRegex(ValueError,"did not advance"):
                monitor.validate_media("https://rumble.com/master.m3u8")

    def test_recent_finite_media_rejected(self):
        with patch.object(monitor,"fetch",return_value="#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:4,\na.ts"):
            with self.assertRaisesRegex(ValueError,"Finite"):
                monitor.validate_media("https://rumble.com/master.m3u8")


class ScheduleTests(unittest.TestCase):
    at = datetime(2026, 12, 15, 20, 15, tzinfo=timezone.utc)

    @staticmethod
    def xml(hour):
        return (f'<tv><channel id="{monitor.ID}"/><programme channel="{monitor.ID}" '
                f'start="20261215{hour}0000 +0000" stop="20261215{hour}3000 +0000">'
                '<title>Verified</title></programme></tv>').encode()

    def refresh(self, previous, build):
        with tempfile.TemporaryDirectory() as tmp:
            guide = Path(tmp) / "epg.xml"
            guide.write_bytes(previous)
            errors, state = [], {}
            with patch.multiple(monitor, GUIDE=guide, PLAYLIST=Path(tmp) / "list.m3u"), \
                 patch.object(monitor, "now", return_value=self.at), \
                 patch.object(monitor.build_epg, "build_epg", side_effect=build), \
                 patch("builtins.print"):
                health, outcome = monitor.refresh_guide(state, errors, force=True)
            data = guide.read_bytes()
            status = guide_status.report(data, state, outcome, self.at)
            return data, errors, status

    def test_all_pages_missing(self):
        old = self.xml(18)
        with patch.object(monitor.build_epg.requests, "get") as get:
            get.return_value.json.return_value = {"error": {"code": "missingtitle"}}
            data, errors, status = self.refresh(old, monitor.build_epg.build_epg)
            self.assertEqual(get.call_count, 6)
        self.assertEqual((data, errors), (old, []))
        self.assertEqual(status["source_status"], "no_new_listings")
        self.assertFalse(status["scrape_succeeded"])
        self.assertEqual(status["status"], "no_current_listings")
        self.assertIsNone(status["last_guide_change"])

    def test_expired_source_keeps_current_guide(self):
        old = self.xml(20)
        data, errors, status = self.refresh(old, lambda: Path("epg.xml").write_bytes(self.xml(18)))
        self.assertEqual((data, errors), (old, []))
        self.assertEqual(status["status"], "current")
        self.assertFalse(status["scrape_succeeded"])

    def test_future_then_recovery(self):
        future, errors, status = self.refresh(self.xml(18), lambda: Path("epg.xml").write_bytes(self.xml(21)))
        self.assertEqual((errors, status["status"]), ([], "future_only"))
        self.assertTrue(status["scrape_succeeded"])
        data, errors, status = self.refresh(future, lambda: Path("epg.xml").write_bytes(self.xml(20)))
        self.assertEqual((errors, status["status"]), ([], "current"))
        self.assertEqual(len(monitor.guide_spans(data)), 2)

    def test_failed_checks_still_fail(self):
        old = self.xml(18)
        for failure in (TimeoutError("timeout"), lambda: Path("epg.xml").write_bytes(b"<broken>")):
            data, errors, status = self.refresh(old, failure)
            self.assertEqual(data, old)
            self.assertTrue(errors[0].startswith("EPG refresh:"))
            self.assertEqual(status["source_status"], "failed")
        _, errors, status = self.refresh(b"<bad>", monitor.build_epg.NoListings())
        self.assertTrue(errors[0].startswith("Published EPG:"))
        self.assertEqual(status["status"], "invalid")

    def test_partial_sweep_keeps_verified_programmes(self):
        def build():
            Path("epg.xml").write_bytes(self.xml(20))
            return {"failed_dates": ["fixture"], "programme_count": 1}
        data, errors, status = self.refresh(self.xml(18), build)
        self.assertEqual(status["status"], "current")
        self.assertEqual(status["source_status"], "partial")
        self.assertFalse(status["scrape_succeeded"])
        self.assertTrue(errors and "partial" in errors[0])
        self.assertEqual(len(monitor.guide_spans(data)), 1)
        self.assertEqual(status["last_source_check"], self.at.isoformat())

    def test_partial_later_date_does_not_discard_current(self):
        from datetime import timedelta
        from zoneinfo import ZoneInfo
        import os
        now = datetime.now(ZoneInfo(monitor.build_epg.SCHEDULE_TIMEZONE))
        calls = []
        def pages(date):
            calls.append(date)
            if date == now.date():
                return [{"start": now.replace(hour=12, minute=0, second=0, microsecond=0),
                         "source_date": date, "show": "Fixture", "episode": "One"}]
            if date == now.date() + timedelta(days=1):
                raise monitor.build_epg.ScheduleAccessLimited("HTTP 429")
            return []
        with tempfile.TemporaryDirectory() as tmp:
            old = Path.cwd()
            try:
                os.chdir(tmp)
                with patch.object(monitor.build_epg, "get_schedule_rows_for_date", side_effect=pages):
                    result = monitor.build_epg.build_epg()
                self.assertEqual(result["programme_count"], 1)
                self.assertEqual(len(result["failed_dates"]), 1)
                self.assertEqual(len(calls), 2)
                self.assertEqual(len(monitor.guide_spans(Path("epg.xml").read_bytes())), 1)
            finally:
                os.chdir(old)

    def test_forbidden_stops_after_one_request(self):
        requests = monitor.build_epg.requests
        response = requests.Response()
        response.status_code = 403
        with patch.object(requests, "get", return_value=response) as get:
            with self.assertRaises(monitor.build_epg.ScheduleAccessLimited):
                monitor.build_epg.get_page_html("Fixture")
            self.assertEqual(get.call_count, 1)

    def test_long_rate_limit_defers_instead_of_retrying(self):
        requests = monitor.build_epg.requests
        response = requests.Response()
        response.status_code = 429
        response.headers["Retry-After"] = "120"
        with patch.object(requests, "get", return_value=response) as get, patch.object(monitor.build_epg.time,"sleep") as sleep:
            with self.assertRaises(monitor.build_epg.ScheduleAccessLimited):
                monitor.build_epg.get_page_html("Fixture")
            self.assertEqual(get.call_count, 1)
            sleep.assert_not_called()

    def test_transient_failure_retries_once(self):
        requests = monitor.build_epg.requests
        failure = requests.Response()
        failure.status_code = 503
        with patch.object(requests, "get") as get, patch.object(monitor.build_epg.time,"sleep"):
            from unittest.mock import Mock
            success = Mock()
            success.json.return_value = {"parse":{"text":{"*":"<html>fixture</html>"}}}
            get.side_effect = [failure, success]
            self.assertEqual(monitor.build_epg.get_page_html("Fixture"), "<html>fixture</html>")
            self.assertEqual(get.call_count, 2)

    def test_unknown_page_is_not_a_schedule_gap(self):
        with patch.object(monitor.build_epg.requests, "get") as get:
            for response in ({"error": {"code": "invalidtitle"}},
                             {"parse": {"text": {"*": "<html>Unexpected page</html>"}}},
                             {"parse": {"text": {"*": ""}}}):
                get.return_value.json.return_value = response
                _, errors, status = self.refresh(self.xml(18), monitor.build_epg.build_epg)
                self.assertTrue(errors)
                self.assertEqual(status["source_status"], "failed")

class RetryTests(unittest.TestCase):
    at = datetime(2026, 12, 29, tzinfo=timezone.utc)
    errors = ["Stream discovery: No validated broadcast: 403 Client Error; page: 403 Client Error",
              "Last known HLS: Last known HLS variants failed validation"]

    def test_delays_and_alerts(self):
        previous = {}
        at = self.at
        for n, minutes in enumerate([10, 20, 40, 60, 60]):
            fields, repeat = monitor.record_failure(previous, at, self.errors, True)
            self.assertEqual(repeat, n > 0)
            previous = dict(fields, playback_status="failed")
            self.assertFalse(monitor.stream_due(previous, at))
            at += monitor.timedelta(minutes=minutes)
            self.assertEqual(at.isoformat(), fields["next_retry_at"])
            self.assertTrue(monitor.stream_due(previous, at))
        self.assertFalse(monitor.record_failure(previous, self.at + monitor.timedelta(days=1), self.errors, True)[1])
        self.assertFalse(monitor.record_failure(previous, at, self.errors, False)[1])
        self.assertFalse(monitor.record_failure(previous, at, ["Guide failed"], True)[1])
        self.assertFalse(monitor.record_failure(previous, at, [self.errors[0]+"; timeout",self.errors[1]], True)[1])

    def test_no_stale_backoff(self):
        for value in ("bad", None, (self.at + monitor.timedelta(days=3)).isoformat()):
            self.assertTrue(monitor.stream_due(dict(playback_status="failed", next_retry_at=value), self.at))
        healthy = dict(playback_status="validated", next_retry_at=(self.at + monitor.timedelta(minutes=10)).isoformat())
        self.assertTrue(monitor.stream_due(healthy, self.at))
        self.assertFalse(monitor.record_failure(healthy, self.at, self.errors, True)[1])

    def test_deferred_run_keeps_failed_health_and_recovery_clears_it(self):
        from contextlib import chdir
        with tempfile.TemporaryDirectory() as directory, chdir(directory), patch.dict(monitor.os.environ, {
                "GITHUB_EVENT_NAME": "schedule", "GITHUB_STEP_SUMMARY": "summary.md"
        }), patch.object(monitor, "now", return_value=self.at), patch.object(monitor, "discover") as discover:
            status = Path("stream-status.json")
            fields, _ = monitor.record_failure({}, self.at, self.errors, True)
            original = json.dumps(dict(fields, playback_status="failed"))
            status.write_text(original)
            with patch("builtins.print"):
                monitor.main(stream_only=True)
            discover.assert_not_called()
            self.assertEqual(status.read_text(), original)
            self.assertIn("still failed", Path("summary.md").read_text())
            discover.return_value = ("verified", {"page": monitor.SEED})
            with patch.dict(monitor.os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
                with patch("builtins.print"):
                    monitor.main(stream_only=True)
            recovered = json.loads(status.read_text())
            self.assertEqual(recovered["playback_status"], "validated")
            self.assertNotIn("next_retry_at", recovered)
            self.assertEqual(recovered["last_verified_at"], self.at.isoformat())


class ProgrammeBlockTests(unittest.TestCase):
    """Regression fixtures based on the January 1–3, 2027 source tables."""

    def rows(self, date, body):
        html = '<table><tr><th>Time</th><th>Show</th><th>Episode</th><th>Image</th></tr>' + body + '</table>'
        with patch.object(monitor.build_epg, 'get_page_html', return_value=html):
            return monitor.build_epg.get_schedule_rows_for_date(date)

    @staticmethod
    def spans(rows):
        return monitor.build_epg.merge_repeated_blocks(sorted(rows, key=lambda r: r['start']))

    @staticmethod
    def clock(row):
        return row['start'].strftime('%H:%M'), row['stop'].strftime('%H:%M')

    def test_january_2_movies_and_following_episodes(self):
        from datetime import date
        rows = self.rows(date(2027, 1, 2), '''
            <tr><td>5:30pm</td><td rowspan="5" colspan="2">Ghostbusters: Afterlife (2021)</td><td rowspan="5"></td></tr>
            <tr><td>6:00pm</td></tr><tr><td>6:30pm</td></tr><tr><td>7:00pm</td></tr><tr><td>7:30pm</td></tr>
            <tr><td>8:00pm</td><td rowspan="6" colspan="2">Spider-Man: Across the Spider-Verse (2023)</td><td rowspan="6"></td></tr>
            <tr><td>8:30pm</td></tr><tr><td>9:00pm</td></tr><tr><td>9:30pm</td></tr><tr><td>10:00pm</td></tr><tr><td>10:30pm</td></tr>
            <tr><td>11:00pm</td><td rowspan="2">Boruto: Naruto Next Generations</td><td>Rivals, Gather!</td><td></td></tr>
            <tr><td>11:30pm</td><td>The Reason I Can't Lose</td><td></td></tr>''')
        result = self.spans(rows)
        self.assertEqual(len(result), 4)
        self.assertEqual([self.clock(x) for x in result], [('16:30','19:00'), ('19:00','22:00'), ('22:00','22:30'), ('22:30','23:00')])
        self.assertEqual([x['episode'] for x in result[2:]], ['Rivals, Gather!', "The Reason I Can't Lose"])

    def test_january_1_to_2_explicit_continuation_and_repeat(self):
        from datetime import date
        first = self.rows(date(2027, 1, 1), '''
            <tr><td>6:30pm</td><td rowspan="4" colspan="2">Happy Feet (2006)</td><td rowspan="4"></td></tr>
            <tr><td>7:00pm</td></tr><tr><td>7:30pm</td></tr><tr><td>8:00pm</td></tr>
            <tr><td>8:30pm</td><td rowspan="4" colspan="2">The Polar Express (2004)</td><td rowspan="4"></td></tr>
            <tr><td>9:00pm</td></tr><tr><td>9:30pm</td></tr><tr><td>10:00pm</td></tr>
            <tr><td>10:30pm</td><td rowspan="3" colspan="2">Happy Feet (2006)<br/>(continues until 12:30am)</td><td rowspan="3"></td></tr>
            <tr><td>11:00pm</td></tr><tr><td>11:30pm</td></tr>''')
        second = self.rows(date(2027, 1, 2), '''
            <tr><td>12:00am</td><td colspan="2">Happy Feet (2006)<br/>(continued from 10:30pm)</td><td></td></tr>
            <tr><td>12:30am</td><td rowspan="4" colspan="2">The Polar Express (2004)</td><td rowspan="4"></td></tr>
            <tr><td>1:00am</td></tr><tr><td>1:30am</td></tr><tr><td>2:00am</td></tr>
            <tr><td>2:30am</td><td>My Little Pony: Friendship is Magic</td><td>Winter Wrap Up</td></tr>''')
        result = self.spans(first + second)
        self.assertEqual(len(result), 5)
        self.assertEqual([self.clock(x) for x in result], [('17:30','19:30'), ('19:30','21:30'), ('21:30','23:30'), ('23:30','01:30'), ('01:30','02:00')])
        self.assertEqual((result[2]['show'], result[2]['episode']), ('Happy Feet (2006)', 'Happy Feet (2006)'))
        # A missing or conflicting next-day note cannot bridge the pages.
        self.assertEqual(self.clock(self.spans(first)[-1]), ('21:30','23:00'))
        conflicting = [dict(second[0], show='Happy Feet (2006) (continued from 10:00pm)')] + second[1:]
        self.assertEqual(len(self.spans(first + conflicting)), 6)

    def test_distinct_cells_are_distinct_airings_even_with_identical_text(self):
        from datetime import date
        rows = self.rows(date(2027, 1, 3), '''
            <tr><td>12:00am</td><td rowspan="4">Boruto: Naruto Next Generations</td><td></td></tr>
            <tr><td>12:30am</td><td></td></tr><tr><td>1:00am</td><td></td></tr><tr><td>1:30am</td><td></td></tr>
            <tr><td>2:00am</td><td>Fixture</td><td>Episode A</td></tr>
            <tr><td>2:30am</td><td>Fixture</td><td>Episode A</td></tr>''')
        self.assertEqual(len(self.spans(rows)), 6)

    def test_long_episode_span_and_missing_next_day(self):
        from datetime import date
        rows = self.rows(date(2027, 1, 2), '''
            <tr><td>10:00pm</td><td rowspan="4">Special</td><td rowspan="4">Long episode</td></tr>
            <tr><td>10:30pm</td></tr><tr><td>11:00pm</td></tr><tr><td>11:30pm</td></tr>''')
        later = self.rows(date(2027, 1, 4), '<tr><td>12:00am</td><td>Special</td><td>Long episode</td></tr>')
        self.assertEqual([self.clock(x) for x in self.spans(rows + later)], [('21:00','23:00'), ('23:00','23:30')])
        self.assertEqual(self.spans(rows + later)[0]['stop'].date(), date(2027, 1, 2))

    def test_actual_xmltv_after_merge_and_previous_guide_replacement(self):
        from datetime import date, timedelta
        from zoneinfo import ZoneInfo
        import os
        import xml.etree.ElementTree as ET
        now = datetime.now(ZoneInfo(monitor.build_epg.SCHEDULE_TIMEZONE))
        rows = self.rows(now.date(), '''
            <tr><td>5:30pm</td><td rowspan="5" colspan="2">Ghostbusters: Afterlife (2021)</td></tr>
            <tr><td>6:00pm</td></tr><tr><td>6:30pm</td></tr><tr><td>7:00pm</td></tr><tr><td>7:30pm</td></tr>
            <tr><td>8:00pm</td><td>Next</td><td>Episode</td></tr>''')
        with tempfile.TemporaryDirectory() as temp:
            cwd = Path.cwd()
            try:
                os.chdir(temp)
                with patch.object(monitor.build_epg, 'get_schedule_rows_for_date', side_effect=lambda day: rows if day == now.date() else []):
                    stats = monitor.build_epg.build_epg()
                data = Path('epg.xml').read_bytes()
            finally:
                os.chdir(cwd)
        self.assertEqual(stats['programme_count'], 2)
        first = ET.fromstring(data).find('programme')
        self.assertEqual(first.findtext('title'), 'Ghostbusters: Afterlife (2021)')
        start, stop = monitor.guide_spans(data)[0]
        self.assertEqual(stop - start, timedelta(hours=2, minutes=30))
        old = ET.fromstring(data)
        film = old.find('programme')
        second = ET.fromstring(ET.tostring(film))
        split = monitor.build_epg.xmltv_datetime(start + timedelta(minutes=90))
        film.set('stop', split)
        second.set('start', split)
        old.append(second)
        combined = monitor.merge_verified_guide(data, ET.tostring(old), start)
        self.assertEqual(len(monitor.guide_spans(combined)), 2)
        self.assertEqual(monitor.guide_spans(combined)[0], (start, stop))
        self.assertNotEqual(monitor.make_playlist(data).splitlines()[0], monitor.make_playlist(ET.tostring(old)).splitlines()[0])
        self.assertEqual(monitor.make_playlist(data).splitlines()[-1], monitor.make_playlist(ET.tostring(old)).splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
