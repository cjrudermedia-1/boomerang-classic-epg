# Boomerang Classic 24/7

Canonical playlist: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/playlist.m3u

Stable HLS master: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/live.m3u8

Canonical XMLTV: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/epg.xml

GitHub Actions checks Jpuffle5's live-only listing every ten minutes, verifies author/title/live metadata, validates the HLS master and media playlist, and decodes live video with FFmpeg. It checks the broadcaster's [Fandom schedule](https://jpuffle5-boomerang-archives.fandom.com/wiki/Jpuffle5_Boomerang_Archives_Wiki) every five minutes when dispatched, before any FFmpeg or playback checks, preserving the configured Central Time offset. Valid partial and future listings can be published; missing programmes are never invented. GitHub's schedule is best-effort, so an external workflow dispatch timer is recommended. The playlist guide URL changes only when XMLTV bytes change, prompting Ledger to rebuild its guide. The stable HLS master keeps the channel URL unchanged across Rumble restarts. The same artifacts are mirrored on GitHub Pages. Invalid updates retain the last good files; the workflow fails visibly when upstream checks fail. GitHub scheduling, upstream availability, client refresh and actual broadcast/guide agreement are not guaranteed. No schedule is invented.
