"""The way out to the Internet, `cm.sh tunnel`, with a played Cloudflare (#119).

The tests build on each other, like those of test_deploy_server.py. The gateway, the
networks and cm.sh are the real ones. Cloudflare is a thread here, and the image of
cloudflared is replaced by fake_cloudflared.py; the real Cloudflare is not reached.
"""

from __future__ import annotations

import base64
import http.client
import http.server
import io
import json
import re
import shlex
import socket
import ssl
import subprocess
import threading
import time
import uuid
import zipfile
from pathlib import Path

import pytest

import test_deploy_server as base
from test_deploy_server import (
    HOME, PASSWORD, PROJECT, RESTART_DOCKER, ROOT, SUDO, _container, _data, _healthy, _pending,
    _run, _wait_for,
)

HOST = "app.center.test"
IMAGE = re.search(
    r"image: (cloudflare/\S+)", (ROOT / "deploy/tunnel.yml").read_text(encoding="utf-8")
)[1]
VISITOR = "203.0.113.7"
# A version that answers people at once and calls itself healthy only after a while, so its
# trial lasts long enough to knock at it.
LONG_TRIAL = '''
import time
_create_app = create_app
def create_app(settings=None):
    app, began = _create_app(settings), time.monotonic()
    @app.middleware("http")
    async def not_yet(request, call_next):
        if request.url.path == "/api/v1/health" and time.monotonic() - began < 20:
            return JSONResponse({}, status_code=503)
        return await call_next(request)
    return app
'''


# --- Cloudflare -------------------------------------------------------------------------


class Cloudflare:
    """Takes connections of the tunnel, and HTTPS requests that it sends through them."""

    def __init__(self, certificate: Path, key: Path) -> None:
        self.secret = uuid.uuid4().hex
        self.visitor = VISITOR
        self.route = True  # the published application was added
        self.names_caller = True
        self.answer: int | None = None  # its own answer instead of the server's
        self._waiting: list[socket.socket] = []
        self._lock = threading.Lock()
        self._listener = socket.create_server(("0.0.0.0", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, args=(self._listener,), daemon=True).start()
        self.web = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), type("Handler", (_Visit,), {"cloud": self})
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)
        self.web.socket = context.wrap_socket(self.web.socket, server_side=True)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()

    def token(self, secret: str | None = None) -> str:
        content = {"a": "0" * 32, "t": str(self.port), "s": secret or self.secret}
        return base64.b64encode(json.dumps(content).encode()).decode()

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            with connection.makefile("rb") as lines:
                good = lines.readline().decode().strip() == self.secret
            try:
                connection.sendall(b"ok\n" if good else b"no\n")
            except OSError:
                good = False
            if good:
                with self._lock:
                    self._waiting.append(connection)
            else:
                connection.close()

    def take(self) -> socket.socket | None:
        end = time.monotonic() + 3
        while time.monotonic() < end:
            with self._lock:
                while self._waiting:
                    found = self._waiting.pop()
                    found.setblocking(False)
                    try:
                        found.recv(1, socket.MSG_PEEK)  # b"" if it was closed meanwhile
                    except BlockingIOError:
                        found.setblocking(True)
                        return found
                    except OSError:
                        pass
                    found.close()
            time.sleep(0.05)
        return None

    def go_away(self) -> None:
        """The center has no Internet."""
        # Without the shutdown the thread in accept() would keep the port open.
        self._listener.shutdown(socket.SHUT_RDWR)
        self._listener.close()
        with self._lock:
            for connection in self._waiting:
                connection.close()
            self._waiting.clear()

    def come_back(self) -> None:
        self._listener = socket.create_server(("0.0.0.0", self.port))
        threading.Thread(target=self._accept, args=(self._listener,), daemon=True).start()


class _Visit(http.server.BaseHTTPRequestHandler):
    cloud: Cloudflare
    protocol_version = "HTTP/1.1"

    def _answer(self) -> None:
        cloud = self.cloud
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/cdn-cgi/trace":
            return self._send(200, f"fl=1\nip={cloud.visitor}\nts=1\n".encode())
        if cloud.answer or not cloud.route:
            return self._send(cloud.answer or 404, b"cloudflare")
        connector = cloud.take()
        if connector is None:
            return self._send(530, b"error code: 1033")
        origin = http.client.HTTPConnection("tunnel", timeout=60)
        origin.sock = connector
        # What a visitor sends as CF-Connecting-IP never gets through; the rest does.
        headers = {
            name: value for name, value in self.headers.items()
            if name.lower() not in ("cf-connecting-ip", "connection")
        }
        if cloud.names_caller:
            headers["CF-Connecting-IP"] = cloud.visitor
        origin.request(self.command, self.path, body or None, {**headers, "Connection": "close"})
        answer = origin.getresponse()
        self._send(answer.status, answer.read(), answer.getheaders())
        origin.close()

    do_GET = do_POST = _answer

    def _send(self, status: int, content: bytes, headers=()) -> None:
        self.send_response(status)
        for name, value in headers:
            if name.lower() not in ("content-length", "transfer-encoding", "connection"):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *_arguments) -> None:
        pass


# --- Helpers ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def cloud(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cloudflare")
    certificate, key = folder / "cert.pem", folder / "key.pem"
    _run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
         "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=DNS:{HOST}",
         "-out", str(certificate), "-keyout", str(key))
    _run("chmod", "644", str(certificate), str(key))
    cloud = Cloudflare(certificate, key)
    cloud.certificate = certificate
    return cloud


@pytest.fixture(scope="module")
def kit(cloud, tmp_path_factory):
    base._require_clean_computer()
    kit = base.Kit(tmp_path_factory.mktemp("tunnel"))
    kit.publish("schema", "1.1.0", '    op.execute("ALTER TABLE classes ADD COLUMN probe text")',
                ending=LONG_TRIAL)
    # The address of the app leads to the thread above, as DNS would lead to Cloudflare.
    script = kit.clone / "CenterManager/deploy/tunnel.sh"
    text = script.read_text(encoding="utf-8")
    assert text.count("{ curl --silent") == 1
    script.write_text(text.replace("{ curl --silent", (
        f"{{ curl --noproxy '*' --connect-to {HOST}:443:127.0.0.1:{cloud.web.server_port} "
        f"--cacert {cloud.certificate} --silent"
    )), encoding="utf-8")
    kit.cm("install")
    _run("docker", "exec", "--interactive", "--env", f"TRIAL_USER_PASSWORD={PASSWORD}",
         _container("server"), "python", "-",
         input=(ROOT / "trial" / "fake_data.py").read_text(encoding="utf-8"))
    yield kit
    _run("docker", "rm", "--force", "centermanager-tunnel-check", check=False)
    base._remove_server(kit)
    _run("docker", "image", "rm", "--force", IMAGE, check=False)


@pytest.fixture(scope="module")
def played(kit):
    """cloudflared that connects to the thread above, under the name of the real image."""
    _run("docker", "build", "--quiet", "--tag", IMAGE, "--file", "-", str(ROOT / "tests_deploy"),
         input=(
             "FROM python:3.12-slim\nCOPY fake_cloudflared.py /cloudflared.py\n"
             "RUN printf '#!/bin/sh\\nexec python -u /cloudflared.py \"$@\"\\n' "
             ">/usr/local/bin/cloudflared && chmod 755 /usr/local/bin/cloudflared\n"
             "USER 65532:65532\nENTRYPOINT [\"cloudflared\"]\n"
         ))
    return kit


def _visit(
    cloud: Cloudflare, path: str, body: bytes | None = None, headers: dict | None = None
) -> tuple[int, bytes, http.client.HTTPMessage]:
    """A request of somebody on the Internet; the path goes out exactly as it is here."""
    context = ssl.create_default_context(cafile=str(cloud.certificate))
    connection = http.client.HTTPSConnection(HOST, timeout=60, context=context)
    # The certificate has to be that of HOST, while the connection goes to this computer.
    connection.sock = context.wrap_socket(
        socket.create_connection(("127.0.0.1", cloud.web.server_port), timeout=60),
        server_hostname=HOST,
    )
    connection.request("GET" if body is None else "POST", path, body, headers or {})
    answer = connection.getresponse()
    content = answer.read()
    connection.close()
    return answer.status, content, answer.headers


def _caller(cloud: Cloudflare, **headers: str) -> str:
    named = {name.replace("_", "-"): value for name, value in headers.items()}
    status, content, _ = _visit(cloud, "/api/v1/caller", headers=named)
    assert status == 200
    return json.loads(content)["address"]


def _is_open(cloud: Cloudflare) -> bool:
    return _visit(cloud, "/api/v1/health")[0] == 200


def _login(cloud: Cloudflare, username: str, password: str = PASSWORD) -> tuple[int, dict]:
    body = {"username": username, "password": password, "client_version": "9.0.0"}
    status, content, _ = _visit(
        cloud, "/api/v1/auth/login", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    return status, json.loads(content)


def _env() -> str:
    return _run("cat", str(HOME / ".env")).stdout


def _setting(name: str) -> str:
    return dict(line.split("=", 1) for line in _env().splitlines() if "=" in line)[name]


def _inspected(container: str) -> dict:
    return json.loads(_run("docker", "inspect", container).stdout)[0]


# --- Before it works --------------------------------------------------------------------


def test_the_pinned_cloudflared_understands_what_it_is_told(kit) -> None:
    """The real image, up to the point where it would call Cloudflare."""
    folder = kit.clone.parent / "real"
    folder.mkdir()
    (folder / "token").write_text("not-a-token")
    _run("chown", "65532", str(folder / "token"))
    _run("chmod", "600", str(folder / "token"))
    mount = f"type=bind,source={folder}/token,target=/run/tunnel-token,readonly"
    done = _run(
        "docker", "run", "--rm", "--cap-drop", "ALL", "--read-only", "--mount", mount, IMAGE,
        "tunnel", "--metrics", "127.0.0.1:2000", "run", "--token-file", "/run/tunnel-token",
        check=False,
    )
    said = done.stdout + done.stderr
    assert done.returncode != 0 and "token is not valid" in said and "not-a-token" not in said
    ready = _run(
        "docker", "run", "--rm", IMAGE, "tunnel", "--metrics", "127.0.0.1:2000", "ready",
        check=False,
    )
    assert ready.returncode != 0 and "2000" in ready.stdout + ready.stderr


def test_nothing_changes_until_cloudflare_has_accepted_the_token(played, cloud) -> None:
    env, server = _env(), _container("server")
    assert "Chưa cài tunnel" in played.cm("tunnel", "status", ok=False)
    assert "chưa cài, chỉ máy này" in played.cm("status")
    assert "không có gì để bỏ" in played.cm("tunnel", "remove")
    for command in ((), ("other",), ("setup", "x")):
        assert "Cách dùng" in played.cm("tunnel", *command, ok=False)
    for host in ("", "localhost", "app center.test", "app.center.test/x", "-a.test", "1.2.3.4"):
        assert "không đúng dạng" in played.cm("tunnel", "setup", answer=f"{host}\n", ok=False)
    for token in ("", "abc", "eyJhIjoiYiJ9"):
        assert "không phải mã" in played.cm("tunnel", "setup", answer=f"{HOST}\n{token}\n", ok=False)
    said = played.cm("tunnel", "setup", answer=f"{HOST}\n{cloud.token('wrong')}\n", ok=False)
    assert "không nhận mã này" in said
    cloud.go_away()
    said = played.cm("tunnel", "setup", answer=f"{HOST}\n{cloud.token()}\n", ok=False)
    cloud.come_back()
    assert "Chưa nối được" in said and "7844" in said
    assert _env() == env and _container("server") == server
    assert not (HOME / "tunnel").exists() and not (HOME / "compose.d/tunnel.yml").exists()
    assert not _run("docker", "ps", "--all", "--quiet", "--filter", "name=tunnel-check").stdout


def test_setup_leads_to_the_missing_route_and_then_checks_from_outside(played, cloud) -> None:
    played.env_before, data = _env(), _data()
    cloud.route = False
    process = subprocess.Popen(
        [*SUDO, played.script, "tunnel", "setup"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    # As people paste it: an address with its scheme, and the whole command.
    process.stdin.write(f"https://{HOST.upper()}/\nsudo cloudflared service install {cloud.token()}\n")
    process.stdin.flush()
    said = ""
    for line in process.stdout:
        said += line
        if "bấm Enter" in line:
            # Nobody has to wait for the person at the web page, above all no backup.
            _run("flock", "--nonblock", str(HOME / ".lock"), "true")
            cloud.route = True
            process.stdin.write("\n")
            process.stdin.flush()
    played.said += said
    assert process.wait(timeout=240) == 0, said + base._log()
    assert "http://gateway:8080" in said and f"Xong. App dùng địa chỉ: https://{HOST}" in said
    assert _data() == data and _healthy()
    modes = _run("stat", "-c", "%a %u", *(
        str(HOME / name) for name in (".env", "tunnel", "tunnel/token", "tunnel/settings")
    )).stdout.split("\n")
    assert modes[:4] == ["600 0", "700 0", "600 65532", "600 0"]
    for name in ("CM_DATABASE_PASSWORD", "CM_JWT_SECRET", "CM_PORT"):
        assert f"{name}={_setting(name)}\n" in played.env_before


# --- What gets through ------------------------------------------------------------------


def test_the_server_sees_who_is_calling_and_no_invented_header(played, cloud) -> None:
    assert _caller(cloud) == VISITOR
    assert _caller(
        cloud, CF_Connecting_IP="198.51.100.1", X_Forwarded_For="198.51.100.2",
        X_Real_IP="198.51.100.3", Forwarded="for=198.51.100.4", True_Client_IP="198.51.100.5",
    ) == VISITOR
    cloud.visitor = "2001:db8::7"
    assert _caller(cloud) == "2001:db8::7"
    cloud.visitor = VISITOR

    # On the port of this computer nobody is believed.
    direct = _run("curl", "--silent", "--noproxy", "*", "--header", "CF-Connecting-IP: 198.51.100.1",
                  f"{base.URL}/api/v1/caller").stdout
    address = json.loads(direct)["address"]
    assert address not in ("198.51.100.1", _setting("CM_SERVER_TRUSTED_PROXIES"))


def test_one_visitor_cannot_lock_the_others_out(played, cloud) -> None:
    cloud.visitor = "203.0.113.50"
    answers = [_login(cloud, f"nobody_{number}", "wrong")[0] for number in range(11)]
    assert answers == [401] * 10 + [429]
    cloud.visitor = VISITOR
    assert _login(cloud, "quanly")[0] == 200


@pytest.mark.parametrize("path", [
    "/", "/docs", "/openapi.json", "/api", "/apis/v1/health", "/API/v1/health", "/server/api/",
    "/api/../docs", "/api/%2e%2e/docs", "/x/..%2fapi/v1/health", "//", "/.env",
])
def test_only_the_api_is_led_to_the_server(played, cloud, path) -> None:
    seen = len(_run("docker", "logs", _container("server")).stdout.splitlines())
    status, content, _ = _visit(cloud, path)
    assert status == 404 and b"nginx" in content, "the gateway answered"
    news = _run("docker", "logs", _container("server")).stdout.splitlines()[seen:]
    # Docker's own look at the health of the server may come in between.
    assert [line for line in news if '"GET /api/v1/health ' not in line] == []


def test_no_answer_may_be_kept_on_the_way(played, cloud) -> None:
    for path, expected in (("/api/v1/health", 200), ("/api/v1/none", 404), ("/api/v1/auth/me", 401)):
        status, _, headers = _visit(cloud, path)
        assert status == expected and headers.get_all("Cache-Control") == ["no-store"]


def test_large_files_and_zips_pass(played, cloud) -> None:
    status, session = _login(cloud, "ketoan")
    assert status == 200
    signed_in = {"Authorization": f"Bearer {session['access_token']}"}
    income = base._sql("SELECT max(id) FROM incomes")
    content = b"%PDF-1.4\n" + bytes(5 * 1024 * 1024 - 9)
    body = (
        b'--x\r\nContent-Disposition: form-data; name="upload_id"\r\n\r\n'
        + str(uuid.uuid4()).encode()
        + b'\r\n--x\r\nContent-Disposition: form-data; name="file"; filename="bill.pdf"\r\n\r\n'
        + content + b"\r\n--x--\r\n"
    )
    status, answer, _ = _visit(
        cloud, f"/api/v1/files/income_voucher/{income}", body,
        {**signed_in, "Content-Type": "multipart/form-data; boundary=x"},
    )
    assert status == 200, answer[:500]
    # With the longest filters that the server takes.
    filters = json.dumps({"search_text": None}).ljust(8192)
    status, answer, _ = _visit(
        cloud, "/api/v1/exports/income_vouchers", headers={**signed_in, "X-Export-Filters": filters}
    )
    assert status == 200, answer[:500]
    with zipfile.ZipFile(io.BytesIO(answer)) as archive:
        assert content in [archive.read(name) for name in archive.namelist()]


def test_no_port_is_open_and_cloudflared_reaches_only_the_gateway(played, cloud) -> None:
    published = {
        service: [
            (binding["HostIp"], binding["HostPort"])
            for bindings in _inspected(_container(service))["NetworkSettings"]["Ports"].values()
            for binding in bindings or []
        ]
        for service in ("server", "postgres", "gateway", "cloudflared")
    }
    assert published == {
        "server": [("127.0.0.1", "8000")], "postgres": [], "gateway": [], "cloudflared": []
    }
    addresses = [
        network["IPAddress"]
        for network in _inspected(_container("server"))["NetworkSettings"]["Networks"].values()
    ]
    probe = (
        "import socket\n"
        f"for target in {[*addresses, 'server', 'postgres', 'gateway']!r}:\n"
        "    try: socket.create_connection((target, 8080 if target == 'gateway' else 8000), 2)\n"
        "    except OSError: print('closed')\n"
        "    else: print('open')\n"
    )
    seen = _run("docker", "exec", _container("cloudflared"), "python", "-c", probe).stdout.split()
    assert len(addresses) == 3 and seen == ["closed"] * 5 + ["open"]


# --- When something is wrong ------------------------------------------------------------


def test_status_names_what_is_wrong_outside(played, cloud) -> None:
    said = played.cm("tunnel", "status")
    assert "đã nối" in said and "server thấy đúng địa chỉ" in said and HOST in said
    assert "đã nối với Cloudflare" in played.cm("status")
    try:
        for code, words in ((403, "Bot Fight Mode"), (404, "Service URL"), (502, "không gọi được")):
            cloud.answer = code
            assert words in played.cm("tunnel", "status", ok=False)
        cloud.answer = None
        cloud.names_caller = False
        assert "không thấy địa chỉ thật" in played.cm("tunnel", "status", ok=False)
    finally:
        cloud.answer, cloud.names_caller = None, True


def test_status_answers_while_another_command_runs(played) -> None:
    holder = subprocess.Popen([*SUDO, "flock", str(HOME / ".lock"), "sleep", "119"])
    try:
        _wait_for(lambda: _run(
            "flock", "--nonblock", str(HOME / ".lock"), "true", check=False).returncode != 0)
        began = time.monotonic()
        assert "đã nối" in played.cm("tunnel", "status")
        assert time.monotonic() - began < 5
        assert "đang chạy" in played.cm("tunnel", "remove", ok=False)
    finally:
        _run("pkill", "-f", f"flock {HOME}/.lock sleep", check=False)
        _run("pkill", "-f", "^sleep 119$", check=False)
        holder.wait()


def test_it_connects_again_when_the_internet_is_back(played, cloud) -> None:
    cloud.go_away()

    def restarts() -> int:
        found = played_container()
        return _inspected(found)["RestartCount"] if found else 0

    def played_container() -> str:
        return _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT, "--filter",
                    "label=com.docker.compose.service=cloudflared").stdout.strip()

    try:
        # It gives up and ends, like the real one, and Docker starts it again.
        _wait_for(lambda: restarts() > 0)
        assert "CHƯA NỐI" in played.cm("tunnel", "status", ok=False)
        assert _healthy(), "on this computer everything goes on"
    finally:
        cloud.come_back()
    _wait_for(lambda: _is_open(cloud))
    assert _caller(cloud) == VISITOR


def test_it_connects_again_after_a_restart_of_docker(played, cloud) -> None:
    data = _data()
    _run(*shlex.split(RESTART_DOCKER))
    _wait_for(lambda: _is_open(cloud))
    assert _caller(cloud) == VISITOR and _data() == data


def test_a_token_that_is_refused_leaves_the_tunnel_as_it_is(played, cloud) -> None:
    before = _run("sha256sum", str(HOME / "tunnel/token")).stdout
    said = played.cm("tunnel", "setup", answer=f"\n{cloud.token('wrong')}\n", ok=False)
    assert "Chưa thay đổi gì" in said and _is_open(cloud)
    assert _run("sha256sum", str(HOME / "tunnel/token")).stdout == before


def test_setup_again_takes_a_new_token_and_keeps_the_address(played, cloud) -> None:
    subnet, cloud.old_token = _setting("CM_TUNNEL_SUBNET"), cloud.token()
    cloud.secret = uuid.uuid4().hex
    said = played.cm("tunnel", "setup", answer=f"\n{cloud.token()}\n")
    assert "bấm Enter" not in said, "the route is there already"
    assert _caller(cloud) == VISITOR and _setting("CM_TUNNEL_SUBNET") == subnet
    assert _run("cat", str(HOME / "tunnel/token")).stdout.strip() == cloud.token()


# --- Together with a change of the version ----------------------------------------------


def test_nobody_gets_in_through_the_tunnel_while_the_version_changes(played, cloud) -> None:
    events = subprocess.Popen(
        [*SUDO, "docker", "events", "--filter", "type=container", "--filter", "event=create",
         "--filter", "type=network", "--filter", "event=connect", "--format", "{{json .Actor}}"],
        stdout=subprocess.PIPE, text=True,
    )
    process = subprocess.Popen(
        [*SUDO, played.script, "update", "schema"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    answers = []
    while process.poll() is None:
        before = _pending().get("STAGE")
        status = _visit(cloud, "/api/v1/caller")[0]
        if before == _pending().get("STAGE") == "changing":
            answers.append(status)
        time.sleep(0.1)
    said = process.communicate()[0]
    assert process.returncode == 0, said + base._log()
    _run("pkill", "-f", "^docker events --filter type=container")
    actors = [json.loads(line) for line in events.communicate()[0].splitlines()]
    trial, = [
        actor["ID"] for actor in actors if actor["Attributes"].get("name") == "centermanager-check"
    ]
    # Some versions of Compose give this container the name of the server as well.
    assert {
        actor["Attributes"]["name"] for actor in actors
        if actor["Attributes"].get("container") == trial
    } == {"centermanager_data", "centermanager_edge"}, "out of the gateway's reach"
    assert answers and 200 not in answers
    _wait_for(lambda: _is_open(cloud))
    assert played.running() == "schema" and _caller(cloud) == VISITOR
    played.cm("rollback", answer="KHOI PHUC\n")
    _wait_for(lambda: _is_open(cloud))


def test_a_newer_clone_brings_its_newer_tunnel(played, cloud) -> None:
    gateway = _container("gateway")
    played.cm("start")
    assert _container("gateway") == gateway, "nothing new, nothing restarted"
    with open(played.clone / "CenterManager/deploy/gateway.conf", "a") as file:
        file.write("# newer\n")
    assert "Cập nhật đường ra" in played.cm("start")
    assert _container("gateway") != gateway
    assert "# newer" in _run(
        "docker", "exec", _container("gateway"), "cat", "/etc/nginx/gateway.conf").stdout
    _wait_for(lambda: _is_open(cloud))


# --- Secrets and the end ----------------------------------------------------------------


def test_the_token_is_nowhere_but_in_its_file(played, cloud) -> None:
    played.cm("logs")
    values = [cloud.old_token, cloud.token(), cloud.secret]
    containers = _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT).stdout.split()
    assert len(containers) == 4
    places = {
        "output": played.said,
        "cm.log": _run("sh", "-c", f"cat {HOME}/logs/*").stdout,
        "containers": _run("docker", "inspect", *containers).stdout,
        "image": _run("docker", "image", "inspect", IMAGE).stdout,
        "settings": _env() + _run("sh", "-c", f"cat {HOME}/tunnel/settings {HOME}/compose.d/*").stdout,
        "processes": _run("ps", "axww", "-o", "args").stdout,
    }
    for container in containers:
        done = _run("docker", "logs", container)
        places[f"log of {container}"] = done.stdout + done.stderr
    assert "Invalid tunnel secret" in places["cm.log"], "the log of the check is kept"
    # Only names of places reach the report of a failed test, never a value.
    leaks = [place for place, content in places.items() if any(v in content for v in values)]
    assert leaks == []
    in_clone = _run("grep", "-rlFf", "-", str(played.clone), check=False, input="\n".join(values))
    assert in_clone.stdout == "" and in_clone.returncode == 1


def test_remove_leaves_a_server_for_this_computer_only(played, cloud) -> None:
    data = _data()
    # As after a removal that was interrupted half-way.
    _run("rm", str(HOME / "compose.d/tunnel.yml"))
    assert "Dữ liệu còn nguyên" in played.cm("tunnel", "remove")
    assert _healthy() and _data() == data
    assert _visit(cloud, "/api/v1/health")[0] == 530
    left = _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT).stdout.split()
    assert sorted(left) == sorted([_container("server"), _container("postgres")])
    networks = _run("docker", "network", "ls", "--filter", PROJECT, "--format", "{{.Name}}").stdout
    assert sorted(networks.split()) == ["centermanager_data", "centermanager_edge"]
    assert not (HOME / "tunnel").exists()
    assert _env() == played.env_before + "CM_TUNNEL_SUBNET=\n"
    assert "chưa cài, chỉ máy này" in played.cm("status")
    assert "không có gì để bỏ" in played.cm("tunnel", "remove")
    # And it can be set up again.
    played.cm("tunnel", "setup", answer=f"{HOST}\n{cloud.token()}\n\n")
    assert _caller(cloud) == VISITOR
