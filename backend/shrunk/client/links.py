"""Database-level interactions for shrunk."""

from typing import Optional, List, Any, Dict, Tuple
from datetime import datetime
from html import escape


from collections.abc import Mapping
from bson.objectid import ObjectId


def access_request_mail(
    link_info: Mapping[str, Any],
    requesting_netid: str,
    owner_netid: str,
    owner_given_name: str,
    accept_url: str,
    deny_url: str,
) -> Dict[str, Any]:
    plaintext_message = f"""Dear {owner_given_name},

You are receiving this message because the user {requesting_netid} has requested
access to edit your link "{link_info["title"]}".

You may follow the following link to accept the request:
    {accept_url}

or the following link to deny the request:
    {deny_url}

Please do not reply to this email. You may direct any questions to oss@oit.rutgers.edu.
"""

    html_message = f"""
<!DOCTYPE html>
<html lang="en-US">
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
        <style>
            * {{
                font-family: Arial, sans-serif;
            }}

            .requesting-user {{
                font-weight: bold;
            }}

            .btn {{
                display: block;
                padding: 10px;
                width: 200px;
                text-align: center;
                color: white;
                font-weight: bold;
                text-decoration: none;
                border-radius: 3px;
                transition: background-color 0.3s ease-in-out;
            }}

            .btn.accept {{
                background-color: #139702;
            }}

            .btn.deny {{
                background-color: #cc0033;
            }}

            .btn.accept:hover {{
                background-color: #18df02;
            }}

            .btn.deny:hover {{
                background-color: #ff0040;
            }}

            .btn:last-of-type {{
                margin-top: 7px;
            }}
        </style>
    </head>
    <body>
        <p>Dear {escape(owner_netid)},</p>

        <p>You are receiving this message because the user <span class="requesting-user">{escape(requesting_netid)}</span>
        has requested access to edit your link &ldquo;{escape(str(link_info["title"]))}&rdquo;. Please use the buttons
        below to accept or deny the request.</p>

        <div>
            <a class="btn accept" href="{escape(accept_url)}">Accept request</a>
            <a class="btn deny" href="{escape(deny_url)}">Deny request</a>
        </div>

        <p>Please do not reply to this email. You may direct any questions to
        <a href="mailto:oss@oit.rutgers.edu">oss@oit.rutgers.edu</a>.</p>
    </body>
</html>
"""

    return {
        "subject": f'{requesting_netid} is requesting edit access to "{link_info["title"]}"',
        "message": plaintext_message,
        "html_message": html_message,
        "from_email": "go-support@oit.rutgers.edu",
        "recipient_list": [f"{owner_netid}@rutgers.edu"],
    }


def link_geoip_pipeline(
    link_id: Optional[ObjectId] = None,
    alias: Optional[str] = None,
    source: Optional[str] = None,
    time_range: Optional[Tuple[datetime, datetime]] = None,
) -> List[Dict[str, Any]]:
    if alias is not None:
        assert link_id is not None

    aggregation = []
    if link_id is not None:
        match: Dict[str, Any]
        if alias is None:
            match = {"$match": {"link_id": link_id}}
        else:
            match = {"$match": {"link_id": link_id, "alias": alias}}

        if source:
            match["$match"]["source"] = source
        if time_range is not None:
            match["$match"]["time"] = {"$gte": time_range[0], "$lte": time_range[1]}

        aggregation.append(match)
    aggregation.append(
        {
            "$facet": {
                "us": [
                    {
                        "$match": {
                            "country_code": "US",
                            "state_code": {"$exists": True, "$ne": None},
                        }
                    },
                    {"$group": {"_id": "$state_code", "value": {"$sum": 1}}},
                    {"$sort": {"_id": 1}},
                    {"$addFields": {"code": "$_id"}},
                    {"$project": {"_id": 0}},
                ],
                "world": [
                    {"$match": {"country_code": {"$exists": True, "$ne": None}}},
                    {"$group": {"_id": "$country_code", "value": {"$sum": 1}}},
                    {"$sort": {"_id": 1}},
                    {"$addFields": {"code": "$_id"}},
                    {"$project": {"_id": 0}},
                ],
            },
        }
    )
    return aggregation
