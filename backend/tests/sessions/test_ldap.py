"""Cover the local LDAP name formatting and fallback behavior."""

import pytest

from shrunk.util import ldap as ldap_util


def test_query_given_name_results_and_fallbacks(monkeypatch):
    def lookup(_netid, **_kwargs):
        return [("uid=alice", {"givenName": [b"Alice"]})]

    monkeypatch.setattr(ldap_util, "_query_netid", lookup)
    assert ldap_util.query_given_name("DEV_ALICE") == "DEV_ALICE"
    assert ldap_util.query_given_name("alice") == "Alice"

    monkeypatch.setattr(ldap_util, "_query_netid", lambda *_args, **_kwargs: None)
    assert ldap_util.query_given_name("alice") == "alice"

    for result in (
        [],
        [("uid=alice", {})],
        [("uid=alice", {"givenName": []})],
        [("uid=alice", {"givenName": [b"\xff"]})],
    ):
        monkeypatch.setattr(ldap_util, "_query_netid", lambda *_args, result=result, **_kwargs: result)
        assert ldap_util.query_given_name("alice") == "alice"


def test_directory_timeout_is_bounded_and_connection_closed(monkeypatch):
    from unittest.mock import Mock
    from shrunk.settings import Settings

    connection = Mock()
    connection.search_s.side_effect = ldap_util.ldap.TIMEOUT("timeout")
    monkeypatch.setattr(ldap_util.ldap, "initialize", lambda _uri: connection)
    settings = Settings.model_construct(
        ldap_uri="ldap://test",
    )
    assert ldap_util._query_netid("alice", settings=settings) is None
    assert connection.set_option.call_args_list[0].args == (ldap_util.ldap.OPT_NETWORK_TIMEOUT, 5.0)
    assert connection.set_option.call_args_list[1].args == (ldap_util.ldap.OPT_TIMEOUT, 5.0)
    connection.unbind_s.assert_called_once()
