"""Resolve only Jpuffle5's live Boomerang Classic broadcast and maintain XMLTV."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote, parse_qs

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
import xml.etree.ElementTree as ET
import build_epg

RAW = "https://raw.githubusercontent.com/cjrudermedia-1/boomerang-classic-epg/main"
PROFILE = "https://rumble.com/user/Jpuffle5"
BROADCAST = json.loads(Path(__file__).with_name("broadcast.json").read_text())
SEED = BROADCAST["page"]
SEED_EMBED = BROADCAST["embed"]
if not re.fullmatch(r"https://rumble\.com/v[a-z0-9]+-boomerang-classic-247\.html", SEED) or not re.fullmatch(r"v[a-z0-9]+", SEED_EMBED):
    raise ValueError("Invalid Boomerang page or embed ID")
ID = build_epg.CHANNEL_ID
STATE = Path("state.json")
GUIDE = Path("epg.xml")
MASTER = Path("live.m3u8")
PLAYLIST = Path("playlist.m3u")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; BoomerangGuideMonitor/1.0)"})
SESSION.mount("https://", HTTPAdapter(max_retries=Retry(total=2, backoff_factor=1,
    status_forcelist=[429, 500, 502, 503, 504], allowed_methods=["GET"])))

def now():
    return datetime.now(timezone.utc)

def fetch(url):
    response = SESSION.get(url, timeout=(8, 25))
    response.raise_for_status()
    return response.text

def title_matches(title):
    return bool(re.fullmatch(r"boomerang\s+classic(?:\s*[-–:|]?\s*(?:24\s*/\s*7|live|livestream|stream))*", title.strip(), re.I))

def safe_url(url):
    p = urlparse(url)
    return p.scheme == "https" and (p.hostname == "rumble.com" or
        (p.hostname or "").endswith(".rumble.cloud") or
        (p.hostname or "").endswith(".rumble.com")) and not p.username and not p.password

def page_url(url):
    p = urlparse(urljoin(PROFILE, url))
    if p.hostname == "rumble.com" and re.fullmatch(r"/v[a-z0-9]+-[^/]+\.html", p.path):
        return "https://rumble.com" + p.path
    return None

# Public user EID in the Jpuffle5 video grid. A display name alone is ambiguous.
CREATOR_EID = "M-Ww6pS1FKk"


def live_grid(html):
    """Extract public live masters from the creator's server-rendered video list."""
    soup = BeautifulSoup(html, "html.parser")
    found = {}
    for script in soup.select('rum-videos-grid script[type="application/json"]'):
        try:
            payload = json.loads(script.get_text())
        except ValueError:
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            continue
        for row in payload["items"]:
            if not isinstance(row, dict) or row.get("object_type") != "video":
                continue
            author = row.get("by")
            if not isinstance(author, dict) or author.get("eid") != CREATOR_EID or (
                author.get("type") != "user" or author.get("name") != "Jpuffle5"
                or author.get("url") != PROFILE
            ):
                continue
            if (row.get("visibility") != "public" or row.get("live") is not True
                    or row.get("livestream_status") != 2 or row.get("live_placeholder") is not False
                    or row.get("is_age_restricted") or row.get("is_premium")
                    or not title_matches(str(row.get("title", "")))):
                continue
            page = row.get("url")
            eid = row.get("eid")
            if (not isinstance(page, str) or not page.startswith("https://rumble.com/v")
                    or page_url(page) != page or not isinstance(eid, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{11}", eid)):
                continue
            # Accept only the actual HLS link supplied for this live item.
            url = f"https://rumble.com/live-hls-dvr/{eid}/playlist.m3u8"
            videos = row.get("videos")
            if not isinstance(videos, list) or not any(
                isinstance(v, dict) and v.get("type") == "hls" and v.get("url") == url for v in videos
            ):
                continue
            try:
                started = datetime.fromisoformat(row["live_streamed_on"])
                if started.tzinfo is None or started > now() + timedelta(minutes=5):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            found[url] = (started, page, url)
    return sorted(found.values(), reverse=True)


def discover_pages(html):
    # RSS item links are text nodes, not HTML anchors.
    if html.lstrip().startswith(("<?xml", "<rss", "<feed")):
        root = ET.fromstring(html)
        pages = []
        for item in root.findall(".//{*}item") + root.findall(".//{*}entry"):
            link = item.find("{*}link")
            if link is None:
                continue
            page = page_url((link.get("href") or link.text or "").strip())
            if page and "boomerang-classic" in page and page not in pages:
                pages.append(page)
        return pages
    soup = BeautifulSoup(html, "html.parser")
    found = []
    for card in soup.select("[video-title][url]"):
        if title_matches(card.get("video-title", "")) and card.get("creator-name", "Jpuffle5").casefold() == "jpuffle5":
            page = page_url(card["url"])
            if page and page not in found:
                found.append(page)
    for link in soup.select("a[href]"):
        page = page_url(link["href"])
        if page and ("boomerang-classic" in page or title_matches(link.get_text(" ", strip=True))) and page not in found:
            found.append(page)
    return found

def embed_id(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select('link[type="application/json+oembed"]'):
        match = re.search(r"/embed/(v[a-z0-9]+)(?:/|$)", unquote(tag.get("href", "")))
        if match:
            return match.group(1)
    match = re.search(r'(?:rumble\.com/embed/|["\x27]video["\x27]\s*:\s*["\x27])(v[a-z0-9]+)', html)
    if not match:
        raise ValueError("No Rumble embed ID")
    return match.group(1)

def canonical_master(url, body):
    if not safe_url(url) or not body.lstrip().startswith("#EXTM3U") or "#EXT-X-ENDLIST" in body:
        raise ValueError("Not a live Rumble HLS master")
    if "#EXT-X-STREAM-INF:" not in body:
        raise ValueError("Expected a master with live variants")
    variants, result = [], []
    for line in body.splitlines():
        line = line.strip()
        def absolute(path):
            value = urljoin(url, path)
            if not safe_url(value):
                raise ValueError("Unexpected HLS host")
            return value
        if line and not line.startswith("#"):
            line = absolute(line)
            variants.append(line)
        elif line.startswith("#"):
            line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + absolute(m[1]) + '"', line)
        result.append(line)
    if not variants:
        raise ValueError("Master has no variants")
    return "\n".join(result) + "\n", variants

def media_edge(body):
    """Find the end of the final complete segment, not the last DVR anchor."""
    edge = None
    duration = None
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            edge = datetime.fromisoformat(line.split(":", 1)[1].replace("Z", "+00:00"))
            if edge.tzinfo is None:
                raise ValueError("Live edge timestamp lacks timezone")
        elif line.startswith("#EXTINF:"):
            duration = float(line.split(":", 1)[1].split(",", 1)[0])
            if not 0 < duration <= 120:
                raise ValueError("Invalid media segment duration")
        elif line and not line.startswith("#"):
            if edge is not None and duration is not None:
                edge += timedelta(seconds=duration)
            duration = None
    if edge is None:
        raise ValueError("No timestamp evidence for recent live segments")
    return edge


def live_sample(url):
    body = fetch(url)
    if re.search(r"(?mi)^#EXT-X-PLAYLIST-TYPE:\s*VOD\s*$", body):
        raise ValueError("Finite media playlist")
    if not body.lstrip().startswith("#EXTM3U") or "#EXT-X-ENDLIST" in body or "#EXTINF:" not in body:
        raise ValueError("Not an active media playlist")
    segments = [x.strip() for x in body.splitlines() if x.strip() and not x.startswith("#")]
    if not segments or not safe_url(urljoin(url, segments[-1])):
        raise ValueError("No safe live media segment")
    edge = media_edge(body)
    if abs((now() - edge).total_seconds()) > 300:
        raise ValueError("Live edge timestamp is stale or invalid")
    return edge, segments[-1]


def validate_media(url):
    edge, segment = live_sample(url)
    probe = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-rw_timeout", "12000000",
        "-live_start_index", "-2", "-i", url, "-map", "0:v:0", "-t", "3",
        "-progress", "pipe:1", "-f", "null", "-"], capture_output=True, text=True, timeout=35)
    if probe.returncode or not any(int(x) > 0 for x in re.findall(r"^frame=(\d+)", probe.stdout, re.M)):
        raise ValueError("FFmpeg could not decode live video")
    # A dead broadcast can still have recent, decodable segments.
    for delay in (0, 6):
        if delay:
            time.sleep(delay)
        latest, tail = live_sample(url)
        if latest > edge and tail != segment:
            return
    raise ValueError("Media did not advance after decoding")

def page_master(page, embed, html):
    """Read the public watch page's own live fields. Never request tracking URLs."""
    soup = BeautifulSoup(html, "html.parser")
    canonical = soup.select_one('link[rel="canonical"][href]')
    author = soup.select_one('a[rel="author"][href]')
    if not canonical or canonical["href"] != page or not author or (
        urljoin(PROFILE, author["href"]).split("?")[0].rstrip("/").casefold() != PROFILE.casefold()
    ):
        raise ValueError("Unconfirmed Rumble page or broadcaster")
    videos = []
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.get_text())
        except ValueError:
            continue
        videos.extend(data if isinstance(data, list) else [data])
    if not any(isinstance(v, dict) and v.get("@type") == "VideoObject"
               and v.get("url") == page and title_matches(v.get("name", ""))
               and v.get("embedUrl") == f"https://rumble.com/embed/{embed}/" for v in videos):
        raise ValueError("Rumble video identity mismatch")
    ids = set()
    for tag in soup.select("img[src]"):
        src = urlparse(tag["src"])
        if (src.scheme, src.netloc, src.path) != ("https", "a.ads.rmbl.ws", "/t"):
            continue
        fields = parse_qs(src.query)
        if (fields.get("content_artist") == ["Jpuffle5"] and fields.get("content_live") == ["1"]
                and len(fields.get("content_title", [])) == 1 and title_matches(fields["content_title"][0])):
            ids.update(fields.get("cveid", []))
    if len(ids) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{11}", next(iter(ids))):
        raise ValueError("No unique live Rumble broadcast ID")
    return "https://rumble.com/live-hls-dvr/" + ids.pop() + "/playlist.m3u8"


def playable_master(url):
    if not safe_url(url):
        raise ValueError("Invalid HLS address")
    master, variants = canonical_master(url, fetch(url))
    errors = []
    for variant in reversed(variants):
        try:
            validate_media(variant)
            return master
        except Exception as exc:
            errors.append(str(exc))
    raise ValueError("No playable live variant: " + "; ".join(errors))


def resolve(page, known_embed=None):
    html = None
    try:
        html = fetch(page)
        embed = embed_id(html)
    except Exception:
        if not known_embed:
            raise
        print("::warning::Video page unavailable; checking saved public embed metadata")
        embed = known_embed
    try:
        raw = fetch("https://rumble.com/embedJS/u3/?request=video&ver=2&v=" + embed)
    except requests.RequestException:
        if not html:
            raise
        url = page_master(page, embed, html)
        print("Using verified live metadata from the public watch page.")
    else:
        data = json.loads(raw)
        if not title_matches(data.get("title", "")) or data.get("author", {}).get("name", "").casefold() != "jpuffle5":
            raise ValueError("Wrong broadcaster or title")
        hls = data.get("u", {}).get("hls", {})
        if data.get("live") != 2 or hls.get("meta", {}).get("live") is not True:
            raise ValueError("Broadcast is not live")
        url = hls.get("url", "")
    return playable_master(url), {"page": page, "embed": embed, "rumble_hls": url}


def recheck_saved(state):
    """Refresh rotating CDN paths only for the previously verified Rumble master."""
    url = state["rumble_hls"]
    if re.fullmatch(r"https://rumble\.com/live-hls-dvr/[A-Za-z0-9_-]{11}/playlist\.m3u8", url):
        try:
            refreshed = playable_master(url)
        except requests.RequestException:
            print("Saved provider master unavailable. Checking previously verified variants.")
        else:
            write_if_changed(MASTER, refreshed.encode())
            return
    _, variants = canonical_master(url, MASTER.read_text())
    for variant in reversed(variants):
        try:
            validate_media(variant)
            return
        except Exception:
            continue
    raise ValueError("Last known HLS variants failed validation")


def discover(state):
    seen, errors = set(), []

    def try_pages(pages):
        for page in pages:
            if not page or page in seen or (len(seen) >= 10 and page not in (SEED, state.get("page"))):
                continue
            seen.add(page)
            try:
                if page == SEED:
                    return resolve(page, SEED_EMBED)
                if page == state.get("page") and state.get("embed"):
                    return resolve(page, state["embed"])
                return resolve(page)
            except Exception as exc:
                errors.append(f"{page}: {exc}")
        return None

    # The profile JSON includes the master even when there are no anchor tags.
    # Only first-party listings can supply a direct master. RSS is a page hint.
    examined = set()
    for listing in (PROFILE + "/livestreams", PROFILE, "https://openrss.org/rumble.com/user/Jpuffle5/livestreams"):
        try:
            html = fetch(listing)
            grid = live_grid(html) if listing.startswith(PROFILE) else []
            pages = discover_pages(html)
        except Exception as exc:
            errors.append(f"{listing}: {exc}")
            print("::warning::Listing unavailable:", exc)
            continue
        for started, page, url in grid[:5]:
            if url in examined:
                continue
            examined.add(url)
            try:
                master = playable_master(url)
            except Exception as exc:
                errors.append(f"{page}: {exc}")
                continue
            # A replacement must never inherit another video's player ID.
            embed = state.get("embed") if page == state.get("page") else None
            if not embed and page == SEED:
                embed = SEED_EMBED
            print("Verified live broadcast from Jpuffle5's public video grid:", page)
            return master, {"page": page, "embed": embed, "rumble_hls": url}
        selected = try_pages(pages)
        if selected:
            return selected
    selected = try_pages((state.get("page"), SEED))
    if selected:
        return selected
    raise RuntimeError("No validated Boomerang Classic broadcast: " + "; ".join(errors))


def guide_spans(data):
    root = ET.fromstring(data)
    if root.tag != "tv" or root.find(f"./channel[@id='{ID}']") is None:
        raise ValueError("Wrong XMLTV channel")
    spans = []
    for p in root.findall("programme"):
        if p.get("channel") != ID or not (p.findtext("title") or "").strip():
            raise ValueError("Invalid XMLTV programme")
        start, stop = [datetime.strptime(p.attrib[k], "%Y%m%d%H%M%S %z") for k in ("start", "stop")]
        if stop <= start or stop - start > timedelta(hours=6):
            raise ValueError("Invalid or implausibly long programme")
        spans.append((start, stop))
    spans.sort()
    if any(a < prior_stop for (_, prior_stop), (a, _) in zip(spans, spans[1:])):
        raise ValueError("Overlapping XMLTV programmes")
    if not spans:
        raise ValueError("No XMLTV programmes")
    return spans

class CoverageGap(ValueError):
    """The XMLTV file is valid but has no programme at the requested time."""


def guide_coverage(data, at=None):
    at = at or now()
    spans = guide_spans(data)
    if not any(a <= at < b for a, b in spans):
        raise CoverageGap("EPG does not cover current time")
    end = at
    for a, b in spans:
        if b <= at:
            continue
        if a > end:
            break
        end = max(end, b)
    return end

def write_if_changed(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)

def make_playlist(guide):
    digest = hashlib.sha256(guide).hexdigest()[:16]
    return (f'#EXTM3U url-tvg="{RAW}/epg.xml?v={digest}"\n'
        f'#EXTINF:-1 tvg-id="{ID}" tvg-name="{build_epg.CHANNEL_NAME}" '
        f'tvg-logo="{build_epg.CHANNEL_ICON}" group-title="DrewLive Fan Made TV",Boomerang Classic\n'
        f'{RAW}/live.m3u8\n').encode()

def merge_verified_guide(candidate, previous, at):
    """New listings win; retain unexpired old listings in gaps, never overlaps."""
    guide_spans(candidate)
    root = ET.fromstring(candidate)
    try:
        guide_spans(previous)
        old = ET.fromstring(previous)
    except (ValueError, ET.ParseError, TypeError, KeyError):
        return candidate
    def interval(p):
        return tuple(datetime.strptime(p.attrib[k], "%Y%m%d%H%M%S %z") for k in ("start", "stop"))
    programmes = root.findall("programme")
    occupied = [interval(p) for p in programmes]
    for p in old.findall("programme"):
        a, b = interval(p)
        if b > at and not any(a < y and x < b for x, y in occupied):
            programmes.append(p)
            occupied.append((a, b))
    for p in root.findall("programme"):
        root.remove(p)
    for p in sorted(programmes, key=lambda p: interval(p)[0]):
        root.append(p)
    ET.indent(root, space="  ")
    result = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    guide_spans(result)
    return result

def refresh_guide(state, problems, force=False):
    try:
        previous = datetime.fromisoformat(state.get("guide_checked_at") or state["guide_updated"])
        refresh = now() - previous >= timedelta(minutes=5)
        guide_coverage(GUIDE.read_bytes())
    except Exception:
        refresh = True
    outcome = "not_due"
    if force or refresh:
        # Build in a temporary directory so a bad scrape never replaces the last good guide.
        cwd = Path.cwd()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    os.chdir(tmp)
                    result = build_epg.build_epg()
                    candidate = Path("epg.xml").read_bytes()
                finally:
                    os.chdir(cwd)
            spans = guide_spans(candidate)
            at = now()
            if not any(stop > at for _, stop in spans):
                raise build_epg.NoListings("Only expired programmes were posted")
            # Preserve previously verified unexpired intervals in gaps while
            # accepting newly posted future listings immediately.
            previous = GUIDE.read_bytes() if GUIDE.exists() else None
            candidate = merge_verified_guide(candidate, previous, at)
            spans = guide_spans(candidate)
            write_if_changed(GUIDE, candidate)
            write_if_changed(PLAYLIST, make_playlist(candidate))
            if candidate != previous:
                state["guide_updated"] = now().isoformat()
            print("Latest published programme ends", max(stop for _, stop in spans).isoformat())
            failed_dates = result.get("failed_dates", []) if isinstance(result, dict) else []
            if failed_dates:
                outcome = "partial"
                problems.append("EPG refresh: partial schedule sweep; retained verified listings")
            else:
                outcome = "available"
                state["last_successful_guide_scrape"] = at.isoformat()
        except build_epg.NoListings as exc:
            outcome = "no_new_listings"
            print(f"::warning::{exc}. Keeping the last verified guide and retrying next run.")
        except Exception as exc:
            outcome = "failed"
            problems.append("EPG refresh: " + str(exc))
    if force or refresh:
        state["guide_checked_at"] = now().isoformat()
        state["guide_source_status"] = outcome
    try:
        end = guide_coverage(GUIDE.read_bytes())
        guide_health = "validated through " + end.isoformat()
        write_if_changed(PLAYLIST, make_playlist(GUIDE.read_bytes()))
    except CoverageGap:
        guide_health = "no current listings"
        print("::warning::No programme covers the current time. Check guide-status.json for coverage.")
    except Exception as exc:
        guide_health = "failed"
        problems.append("Published EPG: " + str(exc))
    return guide_health, outcome

def within_window(value, at, duration):
    try:
        return timedelta(0) <= at - datetime.fromisoformat(value) < duration
    except (TypeError, ValueError):
        return False


def stream_due(previous, at):
    if previous.get("playback_status") != "failed":
        return True
    try:
        return not (at < datetime.fromisoformat(previous["next_retry_at"]) <= at + timedelta(hours=1))
    except (KeyError, TypeError, ValueError):
        return True


def record_failure(previous, at, errors, scheduled):
    # Only group repeated provider refusals, never a new failure or a manual check.
    kind = "source_error"
    if (len(errors) == 2 and errors[0].startswith("Stream discovery: No validated")
            and all("403 Client Error" in item for item in errors[0].split("; "))
            and errors[1] == "Last known HLS: Last known HLS variants failed validation"):
        kind = "provider_403"
    continuing = previous.get("playback_status") == "failed" and previous.get("failure_kind") == kind
    count = previous.get("consecutive_failures", 0) if continuing else 0
    count = count + 1 if isinstance(count, int) and count >= 0 else 1
    delay = min(60, 10 * 2 ** min(count - 1, 3))
    repeat = (scheduled and continuing and kind == "provider_403" and
              within_window(previous.get("last_alert_at"), at, timedelta(days=1)))
    return {
        "failure_kind": kind,
        "consecutive_failures": count,
        "incident_started_at": (previous.get("incident_started_at") if continuing else None) or at.isoformat(),
        "last_alert_at": previous["last_alert_at"] if repeat else at.isoformat(),
        "next_retry_at": (at + timedelta(minutes=delay)).isoformat(),
    }, repeat


def main(guide_only=False, stream_only=False):
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    problems = []
    warnings = []
    discovery_health = "failed"
    playback_health = "unverified"
    guide_health = "checked separately" if stream_only else "unverified"
    if guide_only:
        guide_health, outcome = refresh_guide(state, problems, force=True)
        Path("guide-refresh.txt").write_text(outcome)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                summary.write(f"### Programme guide\n\nSource check: {outcome}. XMLTV: {guide_health}.\n")
                if outcome == "no_new_listings":
                    summary.write("Kept the last verified guide. The next run will check for listings again.\n")
        write_if_changed(STATE, (json.dumps(state, indent=2, sort_keys=True) + "\n").encode())
        print("XMLTV:", guide_health)
        for problem in problems:
            print("::error::" + problem)
        Path("guide-errors.txt").write_text("\n".join(problems))
        return
    status_path = STATE.with_name("stream-status.json")
    try:
        previous_status = json.loads(status_path.read_text())
    except (OSError, ValueError):
        previous_status = {}
    scheduled = stream_only and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    if scheduled and not stream_due(previous_status, now()):
        note = "Playback still failed. Next check due at " + previous_status["next_retry_at"]
        print("::warning::" + note)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                summary.write("### Boomerang playback unavailable\n\n" + note + "\n")
        Path("monitor-errors.txt").write_text("")
        return
    try:
        master, selected = discover(state)
        write_if_changed(MASTER, master.encode())
        state.update(selected)
        discovery_health = "validated"
        playback_health = "validated"
        print("Validated live playback:", selected["page"])
    except Exception as exc:
        discovery_error = "Stream discovery: " + str(exc)
        # Separately verify the last known master, even if Rumble blocks page metadata.
        try:
            recheck_saved(state)
            playback_health = "validated (last known source)"
            discovery_health = "degraded (replacement discovery unverified)"
            warnings.append(discovery_error)
            print("Last known HLS still decodes; discovery remains degraded.")
        except Exception as fallback_exc:
            playback_health = "failed"
            problems.append(discovery_error)
            problems.append("Last known HLS: " + str(fallback_exc))
    if not stream_only:
        guide_health, _ = refresh_guide(state, problems)
    write_if_changed(STATE, (json.dumps(state, indent=2, sort_keys=True) + "\n").encode())
    at = now()
    checked = at.isoformat()
    stream_status = {
        "checked_at": checked,
        "discovery_status": discovery_health,
        "playback_status": playback_health,
        "last_verified_at": checked if playback_health.startswith("validated") else previous_status.get("last_verified_at"),
    }
    if playback_health == "failed":
        fields, repeat = record_failure(previous_status, at, problems, scheduled)
        stream_status.update(fields)
        if repeat:
            warnings.extend(problems)
            problems.clear()
        warnings.append("Playback unavailable. Next check due at " + fields["next_retry_at"])
    elif previous_status.get("playback_status") == "failed":
        print("::notice::Boomerang playback recovered and passed validation.")
    write_if_changed(status_path, (json.dumps(stream_status, indent=2, sort_keys=True) + "\n").encode())
    health = (
        f"Discovery: {discovery_health}\n"
        f"Playback: {playback_health}\n"
        f"XMLTV: {guide_health}\n"
    )
    print(health)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write("## Independent Boomerang health checks\n\n")
            summary.write("\n".join("- " + line for line in health.splitlines()) + "\n")
            if warnings:
                summary.write("\n### Degraded discovery or playback (action may be needed)\n")
                for warning in warnings:
                    summary.write("- " + warning.replace("\n", " ") + "\n")
    for warning in warnings:
        print("::warning::" + warning)
    for problem in problems:
        print("::error::" + problem)
    Path("monitor-errors.txt").write_text("\n".join(problems))
    # Workflow still publishes any independently validated changes, then fails
    # visibly on guide failures and new playback incidents. Discovery-only degradation is
    # a warning when the last verified stream still decodes recent video.
    # No unverified replacements are published.

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--guide-only", action="store_true")
    modes.add_argument("--stream-only", action="store_true")
    args = parser.parse_args()
    main(guide_only=args.guide_only, stream_only=args.stream_only)
