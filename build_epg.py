from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import re
import time
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup


WIKI_API = "https://jpuffle5-boomerang-archives.fandom.com/api.php"

CHANNEL_ID = "boomerang-classic-jpuffle5"
CHANNEL_NAME = "Boomerang Classic"
CHANNEL_ICON = "http://drewlive2423.duckdns.org:9000/Logos/Boomerang.png"
EPG_URL = "https://cjrudermedia-1.github.io/boomerang-classic-epg/epg.xml"

SCHEDULE_TIMEZONE = "America/Chicago"

# Keep the timing adjustment currently being used for TiviMate.
EPG_TIME_SHIFT_HOURS = -1

HOURS_AHEAD = 48


class NoListings(RuntimeError):
    """All schedule requests completed but none supplied usable listings."""


class ScheduleAccessLimited(RuntimeError):
    """The schedule service refused or rate-limited requests; stop this sweep."""


def retry_delay(response):
    """Honor a short Retry-After; defer longer cooldowns to a later run."""
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0, float(value))
    except ValueError:
        try:
            until = parsedate_to_datetime(value)
            return max(0, (until - datetime.now(until.tzinfo)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def request_schedule(params, headers):
    # Two attempts at most. Do not bypass a denial or continue hammering a
    # service that requests a cooldown. Bounded network time per date.
    for attempt in range(2):
        try:
            response = requests.get(WIKI_API, params=params, headers=headers,
                                    timeout=(8, 15))
            response.raise_for_status()
            return response
        except (requests.Timeout, requests.ConnectionError):
            if attempt:
                raise
            time.sleep(2)
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            if status == 403:
                raise ScheduleAccessLimited("Schedule source returned HTTP 403") from None
            if status == 429:
                delay = retry_delay(exc.response)
                if attempt or delay is None or delay > 10:
                    raise ScheduleAccessLimited("Schedule source requested a cooldown (HTTP 429)") from None
                time.sleep(delay)
            elif status in {500, 502, 503, 504} and not attempt:
                delay = retry_delay(exc.response)
                if delay is not None and delay > 10:
                    raise ScheduleAccessLimited("Schedule source requested a cooldown") from None
                time.sleep(2 if delay is None else delay)
            else:
                raise


def date_to_page_title(date_obj):
    return f"{date_obj.strftime('%B')} {date_obj.day}, {date_obj.year}"


def get_page_html(title):
    params = {
        "action": "parse",
        "page": title,
        "format": "json",
        "prop": "text",
        "redirects": "1",
        "maxage": "0",
        "smaxage": "0",
    }

    headers = {
        "User-Agent": "boomerang-classic-epg-builder/1.4",
        "Cache-Control": "no-cache"
    }

    response = request_schedule(params, headers)

    data = response.json()

    if "error" in data:
        error = data["error"]
        if error.get("code") in {"missingtitle", "nosuchpage"}:
            print(f"Skipping unavailable schedule page: {title}")
            return ""
        raise RuntimeError(f"Fandom API error for {title}: {error.get('code', 'unknown')}")

    html = data["parse"]["text"]["*"]
    if not isinstance(html, str) or not html.strip():
        raise ValueError(f"Empty Fandom response for {title}")
    return html


def parse_time_to_24_hour(time_text):
    cleaned = time_text.strip().lower().replace(" ", "")
    match = re.match(r"^(\d{1,2}):(\d{2})(am|pm)$", cleaned)

    if not match:
        return None

    hour = int(match.group(1))
    minute = int(match.group(2))
    ampm = match.group(3)
    if not 1 <= hour <= 12 or not 0 <= minute <= 59:
        return None

    if ampm == "am" and hour == 12:
        hour = 0
    elif ampm == "pm" and hour != 12:
        hour += 12

    return hour, minute


def parse_span_value(value):
    """
    Convert a rowspan or colspan attribute into a safe positive integer.

    Examples:
        "4" becomes 4
        '4""' becomes 4
        an empty or missing value becomes 1
    """
    if value is None:
        return 1

    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""

    raw_value = str(value).strip()
    match = re.search(r"\d+", raw_value)

    if not match:
        return 1

    parsed_value = max(1, int(match.group(0)))

    if raw_value != str(parsed_value):
        print(
            f"Warning: cleaned malformed table span "
            f"{raw_value!r} to {parsed_value}"
        )

    return parsed_value


def extract_table_grid(table, include_origins=False):
    """
    Return table rows with rowspan and colspan values expanded.

    Expanding rowspans keeps continuation episode rows aligned with
    their correct show title.
    """
    grid = []
    active_rowspans = {}

    for row_index, tr in enumerate(table.find_all("tr")):
        row = []
        col_index = 0
        cells = tr.find_all(["td", "th"])

        for cell in cells:
            while col_index in active_rowspans:
                span = active_rowspans[col_index]
                row.append(span["value"])
                span["rows_left"] -= 1

                if span["rows_left"] <= 0:
                    del active_rowspans[col_index]

                col_index += 1

            text = cell.get_text(" ", strip=True)
            # For schedule parsing, preserve the source cell identity. A new
            # episode cell is a new airing even if its text is identical/empty.
            value = (text, (row_index, col_index)) if include_origins else text

            # These now safely handle malformed values such as '4""'.
            rowspan = parse_span_value(cell.get("rowspan"))
            colspan = parse_span_value(cell.get("colspan"))

            for offset in range(colspan):
                row.append(value)

                if rowspan > 1:
                    active_rowspans[col_index + offset] = {
                        "rows_left": rowspan - 1,
                        "value": value,
                    }

            col_index += colspan

        while col_index in active_rowspans:
            span = active_rowspans[col_index]
            row.append(span["value"])
            span["rows_left"] -= 1

            if span["rows_left"] <= 0:
                del active_rowspans[col_index]

            col_index += 1

        if row:
            grid.append(row)

    return grid


def get_schedule_rows_for_date(date_obj):
    timezone = ZoneInfo(SCHEDULE_TIMEZONE)
    title = date_to_page_title(date_obj)
    page_html = get_page_html(title)

    if not page_html:
        return []

    soup = BeautifulSoup(page_html, "html.parser")
    rows = []
    timed_rows = 0

    for table_index, table in enumerate(soup.find_all("table")):
        header_text = table.get_text(" ", strip=True).lower()

        if "time" not in header_text or "show" not in header_text:
            continue

        grid = extract_table_grid(table, include_origins=True)

        for row in grid:
            if len(row) < 2:
                continue

            if row[0][0].strip().lower() == "time":
                continue

            parsed_time = parse_time_to_24_hour(row[0][0])

            if parsed_time is None:
                continue

            timed_rows += 1
            show = row[1][0].strip()
            episode = row[2][0].strip() if len(row) > 2 else ""

            if not show:
                continue

            hour, minute = parsed_time

            start_time = datetime(
                date_obj.year,
                date_obj.month,
                date_obj.day,
                hour,
                minute,
                tzinfo=timezone,
            ) + timedelta(hours=EPG_TIME_SHIFT_HOURS)

            rows.append({
                "start": start_time,
                "source_date": date_obj,
                "show": show,
                "episode": episode,
                "block_id": (table_index, row[1][1], row[2][1] if len(row) > 2 else None),
            })

    if not timed_rows:
        raise ValueError(f"No recognizable schedule rows on existing page: {title}")
    return rows


CONTINUATION = re.compile(r"\s*\((continues until|continued from)\s+(\d{1,2}:\d{2}\s*(?:am|pm))\)\s*$", re.I)
MAX_PROGRAMME = timedelta(hours=6)
SLOT = timedelta(minutes=30)


def continuation_note(text):
    """Separate explicit cross-page continuation annotations from a title."""
    match = CONTINUATION.search(text)
    if not match:
        return text, None, None
    return text[:match.start()].strip(), match.group(1).lower(), parse_time_to_24_hour(match.group(2))


def source_clock(timestamp):
    # Continuation annotations refer to the wiki clock, before the EPG shift.
    original = timestamp - timedelta(hours=EPG_TIME_SHIFT_HOURS)
    return original.hour, original.minute


def join_page_continuation(prior, current):
    """Join only a corroborated continuation, never separate repeat airings."""
    title, direction, end_clock = continuation_note(prior["show"])
    next_title, next_direction, start_clock = continuation_note(current["show"])
    episode = continuation_note(prior["episode"])[0]
    next_episode = continuation_note(current["episode"])[0]
    if (
        direction == "continues until" and next_direction == "continued from"
        and title == next_title and episode == next_episode
        and current["source_date"] - prior["source_date"] == timedelta(days=1)
        and prior["stop"] == current["start"]
        and start_clock == source_clock(prior["start"])
        and end_clock == source_clock(current["stop"])
        and current["stop"] - prior["start"] <= MAX_PROGRAMME
    ):
        return dict(prior, stop=current["stop"], show=title, episode=episode)
    return None


def merge_repeated_blocks(rows):
    """Establish every slot's end, then combine only proven continuations."""
    merged = []
    for index, row in enumerate(rows):
        start = row["start"]
        next_row = rows[index + 1] if index + 1 < len(rows) else None
        stop = next_row["start"] if next_row else start + SLOT
        if next_row and next_row["source_date"] != row["source_date"] and stop - start > SLOT:
            stop = start + SLOT
        if stop - start > MAX_PROGRAMME:
            stop = start + SLOT
        if stop <= start:
            continue

        block = dict(row, stop=stop)
        prior = merged[-1] if merged else None
        if (
            prior and prior["stop"] == start
            and prior["source_date"] == row["source_date"]
            and row.get("block_id") is not None
            and prior.get("block_id") == row["block_id"]
            and prior["show"] == row["show"] and prior["episode"] == row["episode"]
            and stop - prior["start"] <= MAX_PROGRAMME
        ):
            prior["stop"] = stop
        else:
            merged.append(block)

    # Complete each page's row spans before matching the explicit notes on
    # opposite sides of midnight. Without both notes, retain separate entries.
    result = []
    for block in merged:
        joined = join_page_continuation(result[-1], block) if result else None
        if joined:
            result[-1] = joined
        else:
            result.append(block)
    return result


def xmltv_datetime(dt):
    return dt.strftime("%Y%m%d%H%M%S %z")


def build_epg():
    timezone = ZoneInfo(SCHEDULE_TIMEZONE)
    now = datetime.now(timezone)
    # Keep a short history and use a stable horizon instead of changing the
    # playlist hash on every poll merely because a programme ended.
    window_start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    window_end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=3)

    all_rows = []
    failed_dates = []
    # Request today/tomorrow first so a later upstream problem does not
    # discard an already obtained current schedule. Stop on access limits.
    for day_offset in (0, 1, -1, 2, 3, 4):
        date_obj = (now + timedelta(days=day_offset)).date()
        try:
            page_rows = get_schedule_rows_for_date(date_obj)
        except ScheduleAccessLimited as exc:
            failed_dates.append(str(date_obj))
            print(f"::warning::{exc}; remaining schedule dates deferred")
            break
        except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError) as exc:
            failed_dates.append(str(date_obj))
            print(f"::warning::{date_obj}: schedule request failed ({type(exc).__name__})")
            continue
        print(f"{date_obj}: found {len(page_rows)} schedule rows")
        all_rows.extend(page_rows)

    all_rows.sort(key=lambda row: row["start"])
    all_rows = merge_repeated_blocks(all_rows)

    tv = ET.Element("tv", {
        "generator-info-name": "jpuffle5-boomerang-fandom-epg",
        "generator-info-url": EPG_URL,
    })

    channel = ET.SubElement(tv, "channel", {"id": CHANNEL_ID})
    ET.SubElement(channel, "display-name").text = CHANNEL_NAME
    ET.SubElement(channel, "icon", {"src": CHANNEL_ICON})

    programme_count = 0

    for row in all_rows:
        start = row["start"]
        stop = row["stop"]
        if stop <= start:
            continue
        if stop <= window_start:
            continue

        if start >= window_end:
            continue

        if stop > window_end:
            stop = window_end

        programme = ET.SubElement(tv, "programme", {
            "start": xmltv_datetime(start),
            "stop": xmltv_datetime(stop),
            "channel": CHANNEL_ID,
        })

        ET.SubElement(
            programme,
            "title",
            {"lang": "en"},
        ).text = row["show"]

        if row["episode"]:
            ET.SubElement(
                programme,
                "sub-title",
                {"lang": "en"},
            ).text = row["episode"]

            ET.SubElement(
                programme,
                "desc",
                {"lang": "en"},
            ).text = row["episode"]

        programme_count += 1

    if programme_count == 0:
        if failed_dates:
            raise RuntimeError("Schedule sweep incomplete and no valid listings were obtained")
        raise NoListings("No listings posted in the guide window")

    tree = ET.ElementTree(tv)
    ET.indent(tree, space="  ", level=0)
    tree.write("epg.xml", encoding="utf-8", xml_declaration=True)

    print(f"Successfully generated {programme_count} EPG entries.")
    return {"failed_dates": failed_dates, "programme_count": programme_count}


if __name__ == "__main__":
    build_epg()
