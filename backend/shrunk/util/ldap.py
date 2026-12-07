from shrunk.settings import Settings, get_settings

from collections.abc import Callable
from typing import Dict, List, Optional, Tuple, cast

import ldap
import logging

__all__ = ["is_valid_netid", "query_given_name", "is_university_guest"]


def _validate_netid_chars(netid: str) -> bool:
    return netid.isalnum()


def _query_netid(
    netid: str, *, settings: Settings | None = None, logger: logging.Logger | None = None
) -> Optional[List[Tuple[str, Dict[str, List[bytes]]]]]:
    if not _validate_netid_chars(netid):
        return None

    settings = settings or get_settings()
    logger = logger or logging.getLogger("shrunk")
    ldap_uri = settings.ldap_uri
    if not ldap_uri:
        return None

    conn = ldap.initialize(ldap_uri)
    try:
        conn.set_option(ldap.OPT_NETWORK_TIMEOUT, 5.0)
        conn.set_option(ldap.OPT_TIMEOUT, 5.0)
        conn.simple_bind_s(settings.ldap_bind_dn, settings.ldap_cred.get_secret_value())
        query = settings.ldap_query_str.format(netid)
        res = conn.search_s(settings.ldap_base_dn, ldap.SCOPE_ONELEVEL, query)  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=no-member
        return cast(List[Tuple[str, Dict[str, List[bytes]]]], res)
    except ldap.INVALID_CREDENTIALS:  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=no-member
        logger.error("could not bind to LDAP server!")
        return None
    except ldap.SERVER_DOWN:  # pyright: ignore[reportAttributeAccessIssue]  # pylint: disable=no-member
        logger.error(f"LDAP server down: could not validate {netid}")
        return None
    except ldap.TIMEOUT:
        logger.warning("LDAP lookup timed out")
        return None
    finally:
        try:
            conn.unbind_s()
        except ldap.LDAPError:
            logger.debug("LDAP connection was already closed")


def is_valid_netid(
    netid: str,
    *,
    user_exists: Callable[[str], bool] | None = None,
    settings: Settings | None = None,
    logger: logging.Logger | None = None,
) -> bool:
    settings = settings or get_settings()
    logger = logger or logging.getLogger("shrunk")
    if settings.dev_logins and netid.upper().startswith("DEV_"):
        return True

    if user_exists is not None and user_exists(netid):
        logger.debug(f"netid {netid} validated from DB")
        return True

    res = _query_netid(netid, settings=settings, logger=logger)
    return res is not None and res != []


def is_university_guest(netid: str) -> bool:
    if get_settings().dev_logins and netid.upper().startswith("DEV_"):
        return True

    if not is_valid_netid(netid):
        return False

    user_info = query_position_info(netid)
    employee_types = user_info.get("employeeType", [])

    return "GUEST" in employee_types


def query_given_name(netid: str, *, settings: Settings | None = None, logger: logging.Logger | None = None) -> str:
    if netid.upper().startswith("DEV_"):
        return netid

    res = _query_netid(netid, settings=settings, logger=logger)
    if res is None:
        return netid
    try:
        given_name = str(res[0][1]["givenName"][0], "utf8")
        return given_name
    except IndexError, KeyError, UnicodeDecodeError:
        return netid


def query_position_info(
    netid: str, *, settings: Settings | None = None, logger: logging.Logger | None = None
) -> Dict[str, List[str]]:
    """Query LDAP for position info of a given netid. Return a dictionary of
    attributes.

    Args:
        netid (str): The netid of the user to query position info for.

    Returns:
        Dict[str, List[str]]: A dictionary of attributes.
    """
    intermediate = _query_netid(netid, settings=settings, logger=logger)
    if not intermediate:
        return {}

    # The attributes that relate to the user's position in the university
    attributes = ["title", "rutgersEduStaffDepartment", "employeeType"]

    result = {}

    for attr in attributes:
        if attr in intermediate[0][1] and intermediate[0][1][attr]:
            result[attr] = [str(x, "utf8") for x in intermediate[0][1][attr]]
    return result
