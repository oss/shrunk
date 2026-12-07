from typing import Tuple, Optional, Any, Dict, List, cast
import urllib.parse
import collections
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import httpagentparser

__all__ = ["get_human_readable_referer_domain", "browser_stats_from_visits"]


REFERER_STRIP_PREFIXES = ["www.", "amp.", "m.", "l."]
REFERER_NORMALIZE_DOMAINS = [
    "facebook.com",
    "twitter.com",
    "instagram.com",
    "reddit.com",
]
REFERER_MAPPING = {
    "facebook.com": "Facebook",
    "twitter.com": "Twitter",
    "instagram.com": "Instagram",
    "reddit.com": "Reddit",
    "com.google.android.googlequicksearchbox": "Android Search",
    "com.google.android.gm": "GMail App",
    "com.linkedin.android": "LinkedIn App",
}


def daily_visit_range(start: str | None = None, end: str | None = None) -> Tuple[datetime, datetime]:
    end_date = datetime.fromisoformat(end) if end is not None else datetime.now(timezone.utc)
    if end_date.tzinfo is None:
        end_date = end_date.replace(tzinfo=timezone.utc)
    start_date = datetime.fromisoformat(start) if start is not None else end_date - timedelta(days=365)
    if start_date.tzinfo is None:
        start_date = start_date.replace(tzinfo=timezone.utc)
    return start_date, end_date


@lru_cache(maxsize=4096)
def get_human_readable_referer_domain(referer: str) -> str:

    if referer:
        try:
            hostname_opt = urllib.parse.urlparse(referer).hostname
            if hostname_opt is None:
                raise AttributeError("referer URL has no hostname")
            hostname = hostname_opt.lower()

            # Strip off some subdomains that don't convey useful information.
            for pre in REFERER_STRIP_PREFIXES:
                if hostname.startswith(pre):
                    hostname = hostname[len(pre) :]
                    break  # only strip one prefix

            # Some domains are handled specially in stats.js. For these domains,
            # we strip off all subdomains.
            for dom in REFERER_NORMALIZE_DOMAINS:
                if dom in hostname:
                    hostname = dom
                    break

            # Apparently people like to pass our shortened links
            # through... twitter's URL shortener?
            if hostname == "t.co":
                hostname = "twitter.com"

            return REFERER_MAPPING.get(hostname, hostname)
        except ValueError, AttributeError:
            return "Unknown"
    return "Unknown"


def get_referer_domain(visit: Any) -> Optional[str]:
    referer = visit.get("referer")
    if not referer:
        return None
    return cast(str, urllib.parse.urlparse(referer).hostname)


def get_human_readable_browser(browser: str) -> str:
    mapping = {
        "Androidbrowser": "Android Browser",
        "Chromeios": "Chrome",
        "Msedge": "Microsoft Edge",
    }

    return mapping.get(browser.title(), browser)


def get_human_readable_platform(platform: str) -> str:
    mapping = {
        "Chromeos": "ChromeOS",
        "Iphone": "iPhone",
        "Ipad": "iPad",
        "Macintosh": "Mac",
    }

    return mapping.get(platform.title(), platform)


@lru_cache(maxsize=4096)
def get_browser_platform(user_agent: str) -> Tuple[str, str]:
    """
    You can get more User-Agent examples here: https://gist.github.com/pzb/b4b6f57144aea7827ae4
    """

    if not user_agent:
        return "Unknown", "Unknown"

    detected = httpagentparser.detect(user_agent)

    try:
        if "OpenBSD" in user_agent:
            platform = "OpenBSD"
        elif "FreeBSD" in user_agent:
            platform = "FreeBSD"
        elif "NetBSD" in user_agent:
            platform = "NetBSD"
        elif "dist" in detected:
            platform = detected["dist"]["name"]
        else:
            platform = detected["os"]["name"]
        platform = get_human_readable_platform(platform or "Unknown")
    except KeyError:
        platform = "Unknown"

    try:
        if "Vivaldi" in user_agent:
            browser = "Vivaldi"
        else:
            browser = detected["browser"]["name"]
        browser = get_human_readable_browser(browser or "Unknown")
    except KeyError:
        browser = "Unknown"

    return browser, platform


def top_n(stats: Dict[str, int], *, n: int) -> Dict[str, int]:
    if len(stats) >= n:
        freqs = dict(sorted(stats.items(), key=lambda kv: kv[1], reverse=True))
        stats = dict(list(freqs.items())[:n])
        # stats = {key: value for key, value in stats.items() if value >= cutoff}
        # stats = {}
    return stats


class BrowserStats:
    def __init__(self) -> None:
        self.platforms: Dict[str, int] = collections.defaultdict(int)
        self.browsers: Dict[str, int] = collections.defaultdict(int)
        self.referers: Dict[str, int] = collections.defaultdict(int)

    def add(self, visits: List[Any]) -> None:
        for visit in visits:
            browser, platform = get_browser_platform(visit.get("user_agent"))
            self.browsers[browser] += 1
            self.platforms[platform] += 1
            self.referers[get_human_readable_referer_domain(visit.get("referer", "Unknown"))] += 1

    def result(self) -> Any:
        return {
            "browsers": [{"name": b, "y": n} for (b, n) in top_n(self.browsers, n=5).items()],
            "platforms": [{"name": p, "y": n} for (p, n) in top_n(self.platforms, n=5).items()],
            "referers": [{"name": r, "y": n} for (r, n) in top_n(self.referers, n=5).items()],
        }


def browser_stats_from_visits(visits: List[Any]) -> Any:
    stats = BrowserStats()
    stats.add(visits)
    return stats.result()


def anonymized_visit(visit: Any, visitor_id: Any) -> Any:
    visit_anonymized = {
        "link_id": visit["link_id"],
        "alias": visit["alias"],
        "visitor_id": visitor_id,
        "user_agent": visit.get("user_agent", "Unknown"),
        "referer": get_human_readable_referer_domain(visit.get("referer", "Unknown")),
        "state_code": (visit.get("state_code", "Unknown") if visit.get("country_code") == "US" else "Unknown"),
        "country_code": visit.get("country_code", "Unknown"),
        "time": visit["time"],
    }

    if "mid" in visit:
        visit_anonymized["mid"] = visit["mid"]
    if "uid" in visit:
        visit_anonymized["uid"] = visit["uid"]

    return visit_anonymized
