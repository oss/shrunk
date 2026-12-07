"""Test-only real HTTP server launcher; framework details stay outside the tests."""

import argparse
import json


def offline_integrations(patch=setattr):
    import requests
    import ldap

    original_initialize = ldap.initialize

    class Directory:
        def set_option(self, *_args):
            pass

        def unbind_s(self):
            pass

        def simple_bind_s(self, *_args):
            pass

        def search_s(self, _base, _scope, query):
            netid = query.removeprefix("uid=")
            if netid == "serverdown":
                raise ldap.SERVER_DOWN
            attributes = {
                "directoryuser": {
                    "title": [b"Professor"],
                    "rutgersEduStaffDepartment": [b"Computer Science"],
                    "employeeType": [b"STAFF"],
                },
                "directoryguest": {"employeeType": [b"GUEST"]},
            }.get(netid)
            return [(f"uid={netid}", attributes)] if attributes else []

    patch(ldap, "initialize", lambda uri: Directory() if uri == "ldap://shrunk-e2e" else original_initialize(uri))

    original_post = requests.post

    def post(url, **kwargs):
        if not url.startswith("https://safebrowsing.googleapis.com/"):
            return original_post(url, **kwargs)
        body = json.loads(kwargs["data"])
        unsafe = any("malware.testing.google.test" in entry["url"] for entry in body["threatInfo"]["threatEntries"])
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"matches": [{}]} if unsafe else {}).encode()
        return response

    def head(url, **_kwargs):
        response = requests.Response()
        response.url = url
        response.status_code = 200
        return response

    patch(requests, "post", post)
    patch(requests, "head", head)


def capture_mail():
    import asyncio
    from pymongo import MongoClient
    from shrunk.util.mail import Mail

    def send_mail(self, subject, message, from_email, recipient_list, html_message=None, fail_silently=False):
        if self.settings.mail_server == "smtp-fail.testing":
            if fail_silently:
                return 0
            raise OSError("Controlled SMTP failure")
        try:
            asyncio.get_running_loop()
            on_event_loop = True
        except RuntimeError:
            on_event_loop = False
        with MongoClient(**self.settings.mongo_options(), serverSelectionTimeoutMS=5000) as connection:
            connection[self.settings.db_name].mail_events.insert_one(
                {
                    "subject": subject,
                    "message": message,
                    "from_email": from_email,
                    "recipient_list": recipient_list,
                    "html_message": html_message,
                    "on_event_loop": on_event_loop,
                }
            )
        return 1

    setattr(Mail, "send_mail", send_mail)


def capture_github(settings, patch=setattr):
    """Controlled release downloads exercise the real updater against temporary assets."""
    import asyncio
    from io import BytesIO
    import json
    from zipfile import ZipFile
    from pymongo import MongoClient
    import requests

    def get(url, **_kwargs):
        if not url.startswith("https://api.github.com/repos/oss/Shrunk-Outlook-Add-In/") and not url.startswith(
            "https://outlook-assets.testing/"
        ):
            raise OSError("Unexpected offline GET")
        try:
            asyncio.get_running_loop()
            on_event_loop = True
        except RuntimeError:
            on_event_loop = False
        with MongoClient(**settings.mongo_options(), serverSelectionTimeoutMS=5000) as connection:
            connection[settings.db_name].github_events.insert_one({"url": url, "on_event_loop": on_event_loop})
        response = requests.Response()
        response.url = url
        response.status_code = 200
        control = settings.outlook_assets_dir.parent / "github-mode"
        mode = control.read_text() if control.exists() else "success"
        if url.endswith("/releases/latest"):
            response._content = json.dumps(
                {"tag_name": "v-test", "assets_url": "https://api.github.com/repos/oss/Shrunk-Outlook-Add-In/assets"}
            ).encode()
        elif url.endswith("/assets"):
            response._content = json.dumps(
                [
                    {"name": env + ".zip", "browser_download_url": "https://outlook-assets.testing/" + env + ".zip"}
                    for env in ("dev", "prod")
                ]
            ).encode()
        elif mode == "download-failure":
            response.status_code = 503
            response._content = b"Controlled GitHub failure"
        elif mode == "bad-archive":
            response._content = b"not a zip archive"
        else:
            content = BytesIO()
            with ZipFile(content, "w") as archive:
                archive.writestr("nested/addin.js", "new " + url.rsplit("/", 1)[-1])
            response._content = content.getvalue()
        return response

    patch(requests, "get", get)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--offline-integrations", action="store_true")
    args = parser.parse_args()
    if args.offline_integrations:
        offline_integrations()
        capture_mail()
    from shrunk.settings import load_settings
    from shrunk.migrate import run_migrations

    settings = load_settings(args.config)
    if args.offline_integrations:
        capture_github(settings)
    run_migrations(settings)
    import uvicorn
    from shrunk.app import create_app

    app = create_app(settings)
    if args.offline_integrations:
        from fastapi import APIRouter, Request
        from shrunk.api.dependencies import current_token
        from shrunk.http import ContractRoute, LegacyJSONResponse

        probe = APIRouter(route_class=ContractRoute)

        @probe.get("/api/core/__test_token_auth", name="test_token_auth")
        async def token_auth_probe(request: Request):
            return LegacyJSONResponse(await current_token(request, "read:users"))

        app.include_router(probe)
        app.state.contract_routes.extend(probe.routes)
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
