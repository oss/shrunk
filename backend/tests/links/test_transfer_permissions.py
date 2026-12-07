"""Organization membership permits transfers while deletion remains restricted."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bson import ObjectId
import pytest

from shrunk.client.exceptions import BulkLinkValidationError
from shrunk.client.links_async import _validate_bulk_links, is_owner, may_transfer


@pytest.mark.parametrize("role", ["member", "guest", "admin", "site-admin", "outsider"])
def test_organization_transfer_permissions(role):
    org_id, link_id = ObjectId(), ObjectId()
    link = {"_id": link_id, "owner": {"type": "org", "_id": org_id}, "deleted": False}
    members = [] if role in {"outsider", "site-admin"} else [{"netid": "actor", "role": role}]
    org = {"_id": org_id, "members": members}

    async def membership(query):
        if "members.netid" in query:
            return org if members else None
        return org if role == "admin" else None

    db = SimpleNamespace(
        users=SimpleNamespace(
            find_one=AsyncMock(return_value={"roles": [{"role": "admin"}] if role == "site-admin" else []})
        ),
        organizations=SimpleNamespace(
            find_one=AsyncMock(side_effect=membership),
            find=Mock(return_value=SimpleNamespace(to_list=AsyncMock(return_value=[org] if members else []))),
        ),
        urls=SimpleNamespace(
            find_one=AsyncMock(return_value=link),
            find=Mock(return_value=SimpleNamespace(to_list=AsyncMock(return_value=[link]))),
        ),
    )
    assert asyncio.run(may_transfer(db, link_id, "actor", role == "site-admin")) is (role != "outsider")
    assert asyncio.run(is_owner(db, link_id, "actor")) is (role == "admin")
    if role == "outsider":
        with pytest.raises(BulkLinkValidationError):
            asyncio.run(_validate_bulk_links(db, [link_id], [str(link_id)], "actor", "transfer", None))
    else:
        assert asyncio.run(_validate_bulk_links(db, [link_id], [str(link_id)], "actor", "transfer", None)) == [link]
    if role not in {"admin", "site-admin"}:
        with pytest.raises(BulkLinkValidationError):
            asyncio.run(_validate_bulk_links(db, [link_id], [str(link_id)], "actor", "delete", None))
