"""Native Apache smoke test: strip spoofed headers and forward trusted attributes."""

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

import httpx
import pytest

from tests.wire import BACKEND
from tests.wire import servers
from tests.sessions.test_sso_http import KEY


@contextmanager
def apache_proxy(upstream, directory, *, assets=False):
    binary = shutil.which("apache2") or shutil.which("httpd")
    assert binary, "Install apache2-bin (Linux) or enable the system httpd (macOS) for the required SSO smoke test"
    modules = (
        Path("/usr/lib/apache2/modules") if Path("/usr/lib/apache2/modules").exists() else Path("/usr/libexec/apache2")
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = directory / "httpd.conf"
    loaded = ["mpm_event", "authz_core", "proxy", "proxy_http", "headers", "env", "setenvif"]
    if (modules / "mod_log_config.so").exists():
        loaded.append("log_config")
    if assets:
        loaded.extend(["filter", "deflate"])
    if (modules / "mod_unixd.so").exists():
        loaded.append("unixd")
    uid = os.getuid() or 65534
    gid = os.getgid() if os.getuid() else 65534
    text = "\n".join(f'LoadModule {name}_module "{modules}/mod_{name}.so"' for name in loaded)
    if assets:
        text += "\nAddOutputFilterByType DEFLATE text/plain text/html application/javascript application/json\n"
        text += f'Include "{BACKEND.parent}/frontend/httpd/asset-cache.conf"\n'
    config.write_text(
        text
        + f"""
ServerRoot "{directory}"
DefaultRuntimeDir "{directory}"
Listen 127.0.0.1:{port}
ServerName localhost
PidFile "{directory}/httpd.pid"
ErrorLog "{directory}/httpd-error.log"
User "#{uid}"
Group "#{gid}"
Define SHRUNK_SSO_PROXY_SECRET {KEY}
Include "{BACKEND.parent}/frontend/httpd/fastapi-sso.conf"
Header always set Referrer-Policy "strict-origin-when-cross-origin"
Include "{BACKEND.parent}/frontend/httpd/access-request-security.conf"
LogFormat "%m %U %>s" normal
LogFormat "%m [redacted] %>s" redacted
CustomLog "{directory}/access.log" normal env=!shrunk_sensitive_path
CustomLog "{directory}/access.log" redacted env=shrunk_sensitive_path
<Location /login>
    # Synthetic mod_shib environment; no external identity provider is used.
    SetEnv SHIB_UID_1 trustedstaff
    SetEnv SHIB_UID_3 STAFF
    SetEnv SHIB_twoFactorAuth 1
</Location>
<Location />
    Require all granted
</Location>
ProxyPass / {upstream}
ProxyPassReverse / {upstream}
"""
    )
    with (directory / "httpd.log").open("w") as output:
        subprocess.run([binary, "-t", "-f", str(config)], check=True, stdout=output, stderr=subprocess.STDOUT)
        process = subprocess.Popen([binary, "-f", str(config), "-DFOREGROUND"], stdout=output, stderr=subprocess.STDOUT)
        try:
            url = f"http://localhost:{port}/"
            with httpx.Client(base_url=url, timeout=1, trust_env=False) as client:
                deadline = time.monotonic() + 10
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        if client.get("/api/core/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(f"Apache failed to start; inspect {directory}/httpd.log")
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def test_apache_trusted_forwarding(config_file, tmp_path, request):
    server_directory = tmp_path / "servers"
    server_directory.mkdir()
    with servers(
        config_file,
        server_directory,
        SHRUNK_SSO_PROXY_SECRET=KEY,
    ) as subjects:
        index, (backend, db) = (0, subjects)
        directory = tmp_path / f"apache-{index}"
        directory.mkdir()
        spoof = {
            "X-Shrunk-SSO-Key": "attacker",
            "X-Shrunk-Netid": "root",
            "X-Shrunk-Employee-Type": "FACULTY",
            "X-Shrunk-Two-Factor-Auth": "attacker",
        }
        assert backend.get("/login", headers=spoof).status_code == 403
        with apache_proxy(str(backend.base_url), directory) as url:
            with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
                response = client.get("/login", headers=spoof)
                assert response.status_code == 302
                assert response.headers["location"] == "/app/"
                info = client.get("/api/core/user/info").json()
                assert info["netid"] == "trustedstaff"
                assert info["privileges"] == ["facstaff"]
                client.cookies.clear()
                assert client.get("/api/core/user/info", headers=spoof).json() == {"netid": "", "privileges": []}
        assert db.users.count_documents({"netid": "root"}) == 0
        assert db.users.count_documents({"netid": "trustedstaff"}) == 1


def test_apache_redacts_access_request_tokens(config_file, tmp_path):
    backend_directory = tmp_path / "servers"
    backend_directory.mkdir()
    proxy_directory = tmp_path / "proxy"
    proxy_directory.mkdir()
    with servers(config_file, backend_directory) as (backend, db):
        from tests.organizations.test_access_requests import seed_requests, TOKEN

        seed_requests((backend, db))
        with apache_proxy(str(backend.base_url), proxy_directory) as url:
            with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
                token = TOKEN.hex()
                assert client.post("/api/core/devlogins/user").status_code == 200
                response = client.get(f"/api/core/access_request/{token}/accept")
                assert response.status_code == 200
                assert response.headers["referrer-policy"] == "no-referrer"
                assert response.headers["cache-control"] == "no-store"
                assert "form-action 'self'" in response.headers["content-security-policy"]
        access_log = (proxy_directory / "access.log").read_text()
        assert "[redacted]" in access_log
        assert token not in access_log
