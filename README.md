# Boomerang Classic 24/7

Canonical playlist: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/playlist.m3u

Stable HLS master: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/live.m3u8

Canonical XMLTV: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/epg.xml

GitHub Actions checks Jpuffle5's live-only listing every ten minutes, verifies author/title/live metadata, validates the HLS master and media playlist, and decodes live video with FFmpeg. It checks the broadcaster's [Fandom schedule](https://jpuffle5-boomerang-archives.fandom.com/wiki/Jpuffle5_Boomerang_Archives_Wiki) every five minutes when dispatched, before any FFmpeg or playback checks, preserving the configured Central Time offset. Valid partial and future listings can be published; missing programmes are never invented. GitHub's schedule is best-effort, so an external workflow dispatch timer is recommended. The playlist guide URL changes only when XMLTV bytes change, prompting Ledger to rebuild its guide. The stable HLS master keeps the channel URL unchanged across Rumble restarts. The same artifacts are mirrored on GitHub Pages. Invalid updates retain the last good files; the workflow fails visibly when upstream checks fail. GitHub scheduling, upstream availability, client refresh and actual broadcast/guide agreement are not guaranteed. No schedule is invented.

## Schedule gaps

If the schedule has no current or future listings, the monitor keeps the last verified XMLTV file and posts a warning. The next run checks all six dates again. The health report shows `source_status` as `no_new_listings`, `available` or `failed`. Check `status` for actual coverage. A successful run can still have `no_current_listings` or `future_only`. Failed API requests, unrecognized schedule formats, invalid XMLTV and failed playback checks still fail the run.

## Freshness and recovery

Public guide health: https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main/guide-status.json (also mirrored on Pages). Check the timestamp as well as the coverage end; a stopped scheduler leaves an old report. `scrape_succeeded` means a candidate with current or future listings was generated, not that current coverage exists.

### External five-minute timer

Use cron-job.org with a POST request every five minutes (UTC), URL `https://api.github.com/repos/cjrudermedia-1/boomerang-classic-epg/actions/workflows/build-epg.yml/dispatches`, JSON body `{"ref":"main","inputs":{"guide_only":true}}`, and headers `Accept: application/vnd.github+json`, `Content-Type: application/json`, `Authorization: Bearer <fine-grained token>`. Scope that token to this repository with Actions: Read and write only. Keep it in the external scheduler's private request settings, never in the repository. Native schedules continue as backup and perform playback checks every ten minutes when dispatched.

### Immediate Ledger refresh

After an XMLTV change is successfully pushed, the workflow dispatches Ledger's sync with trigger `boomerang` if the repository Actions secret `LEDGER_DISPATCH_TOKEN` is configured. Create a separate fine-grained token scoped only to kibble-ledger with Actions: Read and write, then save it as a secret in this repository. Do not commit tokens. If absent or rejected, the existing 30-minute Ledger timer is the fallback. A dispatch starts a sync, not a guaranteed completed publication.
