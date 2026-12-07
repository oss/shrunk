"""Role administration text."""

from typing_extensions import TypedDict


class RoleFormText(TypedDict):
    title: str
    invalid: str
    grant_title: str
    grantee_text: str
    grant_button: str
    revoke_title: str
    revoke_button: str
    empty: str
    granted_by: str
    allow_comment: bool
    comment_prompt: str


class RoleFormTextOverrides(TypedDict, total=False):
    title: str
    invalid: str
    grant_title: str
    grantee_text: str
    grant_button: str
    revoke_title: str
    revoke_button: str
    empty: str
    granted_by: str
    allow_comment: bool
    comment_prompt: str


class RoleNameEntry(TypedDict):
    name: str
    display_name: str


def _default_text(role: str) -> RoleFormText:
    """Get the default text that apears in a role menu.

    :param role: Role name
    """
    return {
        "title": role,
        "invalid": f"invalid entity for role {role}",
        "grant_title": f"Grant {role}",
        "grantee_text": "Grantee",
        "grant_button": "GRANT",
        "revoke_title": f"Revoke {role}",
        "revoke_button": "REVOKE",
        "empty": f"there is currently nothing with the role {role}",
        "granted_by": "granted by",
        "allow_comment": False,
        "comment_prompt": "Comment",
    }


def blocked_url_text() -> RoleFormText:
    text = _default_text("blocked_url")
    text.update(
        {
            "title": "Blocked URLs",
            "invalid": "Bad URL",
            "grant_title": "Block a URL:",
            "grantee_text": "URL to block",
            "grant_button": "BLOCK",
            "revoke_title": "Unblock a URL",
            "revoke_button": "UNBLOCK",
            "empty": "There are currently no blocked URLs",
            "granted_by": "Blocked by",
        }
    )
    return text
