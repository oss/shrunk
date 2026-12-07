"""Safe Browsing transport and security-state update helpers."""

from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, Optional
import requests
from shrunk.settings import Settings


def safe_browsing_lookup(long_url: str, api_key: str, logger: logging.Logger) -> tuple[bool, str]:
    postBody = {
        "client": {"clientId": "Shrunk-Rutgers", "clientVersion": "2.2"},
        "threatInfo": {
            "threatTypes": [
                "MALWARE",
                "SOCIAL_ENGINEERING",
                "UNWANTED_SOFTWARE",
                "POTENTIALLY_HARMFUL_APPLICATION",
                "THREAT_TYPE_UNSPECIFIED",
            ],
            "platformTypes": ["ANY_PLATFORM"],
            "threatEntryTypes": ["URL"],
            "threatEntries": [
                {"url": long_url},
            ],
        },
    }

    message = "ON"
    r: Optional[requests.Response] = None
    try:
        r = requests.post(
            f"https://safebrowsing.googleapis.com/v4/threatMatches:find?key={api_key}",
            data=json.dumps(postBody),
            timeout=30,
        )
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("matches", []), list):
            raise ValueError("Invalid Safe Browsing response")
        return bool(payload.get("matches", [])), message
    except requests.exceptions.HTTPError:
        message = (
            f"Google Safe Browsing API request failed. Status code: {r.status_code if r is not None else 'unknown'}"
        )
        logger.warning(message)
    except KeyError:
        message = "ERROR: A required key did not exist in the JSON response"
        logger.warning(message)
    except Exception:  # pylint: disable=broad-exception-caught
        message = "An unknown error was detected when calling Google Safe Browsing API"
        logger.warning(message)

    return False, message


SECURITY_TOGGLE_PIPELINE = [
    {"$set": {"enabled": {"$not": ["$enabled"]}}},
    {"$set": {"latest_status": {"$cond": ["$enabled", "ON", "OFF"]}}},
]


def security_state_defaults(settings: Settings) -> dict[str, Any]:
    enabled = settings.google_safebrowse_enabled
    return {"enabled": enabled, "latest_status": "ON" if enabled else "OFF"}


def security_status_update(old_status: str, netid: str, new_status: str) -> dict[str, Any]:
    return {
        "$set": {"status": new_status},
        "$push": {
            "security_update_history": {
                "status_changed_from": old_status,
                "status_changed_to": new_status,
                "netid_of_modifier": netid,
                "timestamp": datetime.now(timezone.utc),
            }
        },
    }


def pending_link_metadata(document: Dict[str, Any]) -> Dict[str, Any]:
    review_fields = {"_id", "status", "netid_of_last_modifier", "security_update_history", "canonical_url"}
    return {key: value for key, value in document.items() if key not in review_fields}
