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

### Independent schedule health and recovery

Schedule requests prioritize today and tomorrow, retry transient failures at
most once, and stop the date sweep on a denial or a long rate-limit cooldown.
A partial sweep can publish verified intervals without replacing them with
invented listings. The health report shows the last source check separately
from the last guide change and last complete successful scrape. A partial
source failure is reported even when retained guide coverage is current.

The full monitor writes `stream-status.json` with independent discovery,
playback and last verified timestamps. It contains no stream URLs. A guide-only
run does not update or imply playback health. A code push runs the guide and
regressions before checking playback. The existing full monitoring
schedule and manual full checks remain unchanged.

Ledger's independent guide heartbeat notices stale or expiring coverage even
when a playlist refresh is intentionally skipped. Its optional
`BOOMERANG_GUIDE_DISPATCH_TOKEN` secret must be scoped only to this repository
with Actions read/write permission; it enables a guide-only recovery request
from Ledger's half-hour timer when the native scheduler is delayed. No token
is installed automatically. A healthy guide cannot verify or restore an
unavailable live endpoint. The last known stream is not declared healthy if
validation fails.

### Replacement broadcasts

The monitor reads public profile links and RSS or Atom entries. The page and
public player ID from Rumble's Embed dialog in `broadcast.json` are a fallback
for one broadcast, never a playback verdict. A replacement still needs matching
broadcaster, title, live flags, recent media and a successful video decode.
Code and hint pushes run the full check after the independent guide update.

### Public watch page recovery

If the player metadata request fails, the monitor can identify a live broadcast
from Rumble's public watch page. It requires a matching canonical page, author,
structured video title and embed ID, plus a unique live broadcast ID from the
page. It reads those fields locally without requesting tracking URLs. An
explicit offline response from the player rejects the candidate. The monitor
still checks the provider master, recent segment timestamps and FFmpeg playback.

If discovery is unavailable, the monitor can refresh the last verified provider
master to follow CDN changes. A failed decode cannot replace the saved master.
Check `stream-status.json` for playback and discovery separately. A previous
source can continue to play even if a replacement broadcast cannot be found.

### Automatic broadcast changes

Each full check reads the public video grid on Jpuffle5's livestreams page
and profile. Newest live items are checked first. The account ID, profile,
title, public visibility, live flags and exact provider-supplied HLS URL
must agree. The check requires recent segments, decoded frames and an
advancing video playlist. A replacement can have a different page, player
ID and master URL. It does not need an edit to `broadcast.json`.

The independent hourly Boomerang Health Watch runs the same checks from
a second environment when GitHub schedules lag or cannot see the listing.
A verified change keeps the public `live.m3u8` address and XMLTV ID.
The watch commits only stream changes against the current branch head.
A push changing `live.m3u8` also refreshes the Pages mirror. After publication,
the optional Ledger dispatch can request an early sync. The existing Ledger
timer checks the same address independently, including when the previous
broadcast ended and was excluded. No dispatch token is required for this route.

If the provider withholds the listing or no candidate passes validation,
the last verified file stays in place. Playback can be unavailable until a
new broadcast passes. The monitor cannot force the player to reload a stream
that is already open.
