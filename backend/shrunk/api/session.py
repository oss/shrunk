"""Browser session routes."""

from collections.abc import Callable
from typing import Any, Coroutine

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response
from datetime import datetime, timedelta, timezone
import secrets

from shrunk.http import ContractRoute

router = APIRouter(prefix="/api/core", route_class=ContractRoute)


async def establish_session(
    request: Request, netid: str, *, independent_eligibility: bool = True, guest_only: bool = False
) -> None:
    old_id = request.session.get("sid")
    if old_id:
        await request.app.state.db.browser_sessions.delete_one({"_id": old_id})
    session_id = secrets.token_urlsafe(32)
    await request.app.state.db.browser_sessions.insert_one(
        {
            "_id": session_id,
            "netid": netid,
            "independent_eligibility": independent_eligibility,
            "guest_only": guest_only,
            "expires_at": datetime.now(timezone.utc)
            + timedelta(seconds=request.app.state.settings.session_lifetime_seconds),
        }
    )
    request.session.clear()
    request.session.update({"sid": session_id, "user": {"netid": netid}})


class LogoutResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    redirect_to: str | None = Field(default=None, serialization_alias="redirect-to")


@router.post(
    "/logout",
    name="logout",
    response_model=LogoutResponse,
    response_model_exclude_unset=True,
)
async def logout(request: Request) -> LogoutResponse:
    if "user" not in request.session:
        return LogoutResponse()
    netid = request.session["user"]["netid"]
    await request.app.state.db.browser_sessions.delete_one({"_id": request.session.get("sid")})
    request.app.state.logger.info(
        "user logged out",
        extra={
            "event_type": "authentication",
            "action": "logout",
            "outcome": "success",
        },
    )
    request.session.clear()
    if request.app.state.settings.dev_logins and netid in {
        "DEV_USER",
        "DEV_FACSTAFF",
        "DEV_PWR_USER",
        "DEV_ADMIN",
        "DEV_GUEST",
    }:
        return LogoutResponse()
    return LogoutResponse(redirect_to="/shibboleth/Logout")


dev_router = APIRouter(prefix="/api/core/devlogins", route_class=ContractRoute)


class LoginResponse(BaseModel):
    status: str = "success"


def developer_login(
    netid: str, display_name: str, role: str
) -> Callable[[Request], Coroutine[Any, Any, LoginResponse]]:
    async def login(request: Request) -> LoginResponse:
        from shrunk.client.users_async import initialize_user

        request.app.state.logger.info(f"successful dev login with netid {netid}")
        await initialize_user(request.app.state.db, netid, role)
        await establish_session(request, netid)
        return LoginResponse()

    return login


dev_router.add_api_route(
    "/user",
    developer_login("DEV_USER", "Dev User", "whitelisted"),
    methods=["POST"],
    name="devlogins.user",
    response_model=LoginResponse,
)

dev_router.add_api_route(
    "/guest",
    developer_login("DEV_GUEST", "Dev Guest", "guest"),
    methods=["POST"],
    name="devlogins.guest",
    response_model=LoginResponse,
)

dev_router.add_api_route(
    "/whitelisted",
    developer_login("DEV_WHITELISTED", "Dev Whitelisted", "whitelisted"),
    methods=["POST"],
    name="devlogins.whitelisted",
    response_model=LoginResponse,
)

dev_router.add_api_route(
    "/facstaff",
    developer_login("DEV_FACSTAFF", "Dev FacStaff", "facstaff"),
    methods=["POST"],
    name="devlogins.facstaff",
    response_model=LoginResponse,
)

dev_router.add_api_route(
    "/power",
    developer_login("DEV_PWR_USER", "Dev Power user", "power_user"),
    methods=["POST"],
    name="devlogins.power",
    response_model=LoginResponse,
)

dev_router.add_api_route(
    "/admin",
    developer_login("DEV_ADMIN", "Dev Admin", "admin"),
    methods=["POST"],
    name="devlogins.admin",
    response_model=LoginResponse,
)


async def sso_login(request: Request) -> Response:
    import secrets

    from pydantic import ValidationError
    from starlette.exceptions import HTTPException
    from werkzeug.utils import redirect

    from shrunk.client.users_async import reconcile_sso_roles
    from shrunk.models.session import SSOAttributes, sso_roles

    settings = request.app.state.settings
    key = settings.sso_proxy_secret.get_secret_value()
    supplied = request.headers.get("X-Shrunk-SSO-Key", "")
    if not key or not secrets.compare_digest(supplied.encode(), key.encode()):
        raise HTTPException(403)
    try:
        attributes = SSOAttributes.model_validate(
            {
                "netid": request.headers.get("X-Shrunk-Netid"),
                "employeeType": request.headers.get("X-Shrunk-Employee-Type"),
                "twoFactorAuth": request.headers.get("X-Shrunk-Two-Factor-Auth"),
            }
        )
        if settings.require_2fa and not attributes.has_two_factor_auth:
            managed = None
        else:
            user = await request.app.state.db.users.find_one({"netid": attributes.netid})
            roles = [role.get("role") for role in user.get("roles", [])] if user else []
            if "guest" in roles and not await request.app.state.db.organizations.find_one(
                {"members.netid": attributes.netid, "deleted": False}, {"_id": 1}
            ):
                roles = [role for role in roles if role != "guest"]
            managed = sso_roles(attributes, roles, settings)
    except (ValidationError, PermissionError) as error:
        request.app.state.logger.info("login: failed SSO login", extra={"reason": str(error)})
        raise HTTPException(403) from error
    if managed is not None:
        # Persist only roles SSO owns; guest/whitelisted are admin grants, read here but never written back,
        # so an admin revocation that overlaps this login stays effective.
        sso_owned = [role for role in managed if role in ("admin", "facstaff")]
        if sso_owned:
            await reconcile_sso_roles(request.app.state.db, attributes.netid, sso_owned)
        request.app.state.logger.info(
            f"login: SSO login by {attributes.netid}",
            extra={"event_type": "authentication", "action": "login", "actor": attributes.netid, "outcome": "success"},
        )
        independent_eligibility = bool({"admin", "facstaff"}.intersection(managed))
        await establish_session(
            request,
            attributes.netid,
            independent_eligibility=independent_eligibility,
            guest_only=not independent_eligibility and "whitelisted" not in managed,
        )
    response = redirect("/app/")
    return Response(response.get_data(), status_code=response.status_code, headers=dict(response.headers))
