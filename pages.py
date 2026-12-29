"""Render a web fallback without presenting expired streams as current."""
from html import escape
import json
from pathlib import Path

import monitor


def render(state, status):
    page = monitor.page_url(state.get("page") or "")
    verified = status.get("playback_status", "").startswith("validated")
    target = page if verified and page else monitor.SEED
    checked = escape(status.get("checked_at") or "unavailable")
    result = "Verified" if verified else "Unverified"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Boomerang Classic</title>
<style>
body{{font:1.05rem/1.55 system-ui,sans-serif;max-width:38rem;margin:7vh auto;padding:1.5rem;color:#162236}}
h1{{line-height:1.15}}a{{color:#134ea8}}nav a{{display:inline-block;margin:0 1rem .65rem 0}}
small{{overflow-wrap:anywhere;color:#4a576b}}
</style></head><body><main>
<h1>Boomerang Classic</h1>
<nav><a href="{escape(target, quote=True)}">Open broadcast on Rumble</a>
<a href="{monitor.PROFILE}/livestreams">Jpuffle5 livestreams</a></nav>
<p>IPTV playback at last check: <strong>{result}</strong><br><small>{checked}</small></p>
<nav><a href="epg.xml">XMLTV guide</a><a href="guide-status.json">Guide status</a>
<a href="playlist.m3u">IPTV playlist</a><a href="stream-status.json">Stream status</a>
<a href="state.json">Last saved source</a></nav>
</main></body></html>"""


if __name__ == "__main__":
    state = json.loads(Path("state.json").read_text())
    status = json.loads(Path("stream-status.json").read_text()) if Path("stream-status.json").exists() else {}
    Path("public_site/index.html").write_text(render(state, status), encoding="utf-8")
