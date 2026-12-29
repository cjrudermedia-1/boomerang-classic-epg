"""Publish a small guide-only health report without exposing stream credentials."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

import monitor


def report(data, state, outcome, at):
    result = {
        "checked_at": at.isoformat(),
        "last_guide_change": state.get("guide_updated"),
        "last_successful_scrape": state.get("last_successful_guide_scrape"),
        "last_source_check": state.get("guide_checked_at"),
        "status": "invalid",
        "current_title": None,
        "current_real_until": None,
        "next_programme_at": None,
        "latest_programme_end": None,
        "programme_count": 0,
        "guide_sha256": hashlib.sha256(data).hexdigest(),
        "scrape_succeeded": outcome == "available",
        "source_status": outcome,
    }
    try:
        spans = monitor.guide_spans(data)
        result["programme_count"] = len(spans)
        result["latest_programme_end"] = max(b for _, b in spans).isoformat()
        future = [a for a, _ in spans if a > at]
        if future:
            result["next_programme_at"] = min(future).isoformat()
        result["status"] = "future_only" if future else "no_current_listings"
        try:
            result["current_real_until"] = monitor.guide_coverage(data, at).isoformat()
            result["status"] = "current"
        except monitor.CoverageGap:
            pass
        for p in ET.fromstring(data).findall("programme"):
            a, b = [datetime.strptime(p.attrib[k], "%Y%m%d%H%M%S %z") for k in ("start", "stop")]
            if a <= at < b:
                result["current_title"] = p.findtext("title")
                break
    except (ValueError, KeyError, ET.ParseError):
        pass
    return result


if __name__ == "__main__":
    state = json.loads(Path("state.json").read_text())
    outcome = Path("guide-refresh.txt").read_text().strip()
    result = report(Path("epg.xml").read_bytes(), state, outcome, datetime.now(timezone.utc))
    monitor.write_if_changed(Path("guide-status.json"), (json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
    print("EPG health:", result["status"], "through", result["current_real_until"])
