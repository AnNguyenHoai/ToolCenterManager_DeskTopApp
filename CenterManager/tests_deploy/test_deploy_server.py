"""deploy/cm.sh on a real Docker: install, update, failure, interruption, rollback (#111).

The tests build on each other, in the order of the file. They need root (or sudo without
a password) and a computer without an installed server: they use the real folder, the
real container names and port 8000, and delete them at the end.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = Path("/srv/centermanager")
CONFIG = Path("/etc/centermanager.conf")
URL = "http://127.0.0.1:8000"
SUDO = [] if os.geteuid() == 0 else ["sudo", "-n"]
PROJECT = "label=com.docker.compose.project=centermanager"
RESTART_DOCKER = os.environ.get("CM_TEST_RESTART_DOCKER", "systemctl restart docker")
PASSWORD = "Mat-Khau-Thu-111"


def _schema_head() -> str:
    """The newest server migration, read from the files: this job installs no alembic."""
    versions = ROOT / "src" / "centermanager_server" / "migrations" / "versions"
    texts = [path.read_text(encoding="utf-8") for path in versions.glob("*.py")]
    revisions, parents = (
        {found[1] for text in texts if (found := re.search(pattern, text, re.M))}
        for pattern in (r'^revision\b.*?= *"(\w+)"', r'^down_revision\b.*?= *"(\w+)"')
    )
    (head,) = revisions - parents
    return head


SCHEMA_HEAD = _schema_head()

MIGRATION = '''
from alembic import op
revision = "test_{name}"
down_revision = "{head}"
branch_labels = depends_on = None
def upgrade():
{body}
'''
# Committed before the migration fails, so only the dump can bring the data back.
DESTROY = '''    with op.get_context().autocommit_block():
        op.execute("TRUNCATE students, incomes CASCADE")
'''


def _run(*command: str, check: bool = True, **options) -> subprocess.CompletedProcess:
    done = subprocess.run(
        [*SUDO, *command], capture_output=True, text=True, encoding="utf-8", **options
    )
    assert not check or done.returncode == 0, f"{command}\n{done.stdout}{done.stderr}"
    return done


def _wait_for(what, seconds: float = 90) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, f"waited too long for {what}"
        time.sleep(0.3)


class Kit:
    """A clone as on the PO's computer, and an origin that gets newer versions."""

    def __init__(self, folder: Path) -> None:
        self.origin = folder / "origin"
        self.clone = folder / "clone"
        self.script = str(self.clone / "CenterManager" / "deploy" / "cm.sh")
        self.said = ""  # everything cm.sh ever printed
        self._git(folder, "clone", "--quiet", str(ROOT.parent), str(self.origin))
        self.start = self._git(self.origin, "rev-parse", "HEAD")
        self._git(folder, "clone", "--quiet", str(self.origin), str(self.clone))
        self.versions = {"start": self.start}

    @staticmethod
    def _git(folder: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@centermanager.invalid",
             "-c", "advice.detachedHead=false", *arguments],
            cwd=folder, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def publish(
        self, name: str, version: str, migration: str = "", broken: bool = False, ending: str = ""
    ) -> None:
        """A tagged version in the origin that differs from the installed one.

        ``ending`` goes to the end of the module of the server.
        """
        self._git(self.origin, "checkout", "--quiet", self.start)
        code = self.origin / "CenterManager"
        (code / "VERSION").write_text(version + "\n")
        package = code / "src" / "centermanager_server"
        if migration:
            (package / "migrations" / "versions" / f"test_{name}.py").write_text(
                MIGRATION.format(name=name, head=SCHEMA_HEAD, body=migration)
            )
        if broken:
            ending = 'raise RuntimeError("this version cannot start")\n'
        if ending:
            with open(package / "app.py", "a") as file:
                file.write(f"\n{ending}")
        self._git(self.origin, "add", "--all")
        self._git(self.origin, "commit", "--quiet", "-m", name)
        self._git(self.origin, "tag", name)
        self.versions[name] = self._git(self.origin, "rev-parse", "HEAD")

    def cm(self, *arguments: str, ok: bool | None = True, answer: str = "") -> str:
        done = _run(self.script, *arguments, check=False, input=answer)
        output = done.stdout + done.stderr
        self.said += output
        if ok is not None:
            assert (done.returncode == 0) == ok, output + _log()
        return output

    def running(self) -> str:
        """The name of the version whose image the server container has."""
        image = _run("docker", "inspect", "--format", "{{.Config.Image}}", _container("server"))
        commit = image.stdout.strip().rpartition(":")[2]
        return next(name for name, value in self.versions.items() if value == commit)


def _log() -> str:
    return _run("tail", "-n", "60", str(HOME / "logs/cm.log"), check=False).stdout


def _container(service: str) -> str:
    return _run(
        "docker", "ps", "--quiet", "--filter", PROJECT,
        "--filter", f"label=com.docker.compose.service={service}",
    ).stdout.strip()


def _sql(statement: str) -> str:
    return _run(
        "docker", "exec", _container("postgres"), "psql", "-X", "-q", "-t", "-A",
        "-v", "ON_ERROR_STOP=1", "-U", "centermanager", "-c", statement,
    ).stdout.strip()


def _data() -> tuple[str, str]:
    """Every row of every table, every sequence, and every attached file."""
    rows = _sql(r"""
        SELECT table_name, query_to_xml(format(
            'SELECT count(*), md5(string_agg(t::text, E''\n'' ORDER BY t::text)) FROM %I t',
            table_name), false, true, '')
        FROM information_schema.tables WHERE table_schema = 'public'
        UNION ALL SELECT sequencename, last_value::text::xml FROM pg_sequences ORDER BY 1
    """.replace("last_value::text::xml", "xmlelement(name v, last_value)"))
    files = _run("sh", "-c", f"cd {HOME}/files && find . -type f -exec sha256sum {{}} + | sort")
    return rows, files.stdout


def _request(path: str, body: dict | None = None) -> tuple[int, str]:
    request = urllib.request.Request(
        URL + path, data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""
    except OSError:
        return 0, ""


def _images() -> set[str]:
    return set(_run(
        "docker", "image", "ls", "--format", "{{.Tag}}", "centermanager-server"
    ).stdout.split())


def _healthy() -> bool:
    return _request("/api/v1/health")[0] == 200


def _can_sign_in() -> bool:
    return _request("/api/v1/auth/login", {
        "username": "quanly", "password": PASSWORD, "client_version": "1.0.0",
    })[0] == 200


def _pending() -> dict[str, str]:
    text = _run("cat", str(HOME / "pending"), check=False).stdout
    return dict(line.split("=", 1) for line in text.splitlines())


def _dumps() -> list[str]:
    return _run("ls", str(HOME / "backups")).stdout.split()


def _require_clean_computer() -> None:
    # Never on a computer that has a server: the end deletes everything.
    assert not HOME.exists() and not CONFIG.exists(), "this is not a clean computer"
    assert not _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT).stdout


def _remove_server(kit: Kit) -> None:
    containers = _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT).stdout.split()
    if containers:
        _run("docker", "rm", "--force", *containers)
    _run("docker", "network", "prune", "--force", "--filter", PROJECT)
    _run("rm", "-rf", str(HOME), str(CONFIG))
    for commit in kit.versions.values():
        _run("docker", "image", "rm", f"centermanager-server:{commit}", check=False)


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    _require_clean_computer()
    kit = Kit(tmp_path_factory.mktemp("deploy"))
    kit.publish("code", "1.0.1")
    kit.publish("schema", "1.1.0", '    op.execute("ALTER TABLE classes ADD COLUMN probe text")')
    kit.publish("bad", "1.2.0", DESTROY + '    raise RuntimeError("this migration fails")')
    kit.publish("dead", "1.3.0", DESTROY, broken=True)
    kit.publish("slow", "1.4.0", DESTROY + '    op.execute("SELECT pg_sleep(300)")')
    yield kit
    _remove_server(kit)


def test_install_on_a_clean_computer(kit) -> None:
    assert "cm.sh install" in kit.cm("status", ok=False)
    said = kit.cm("install")
    assert "Xong" in said
    assert _healthy() and kit.running() == "start"
    assert _run("stat", "-c", "%a %U", str(HOME / ".env")).stdout.split() == ["600", "root"]
    assert _run("stat", "-c", "%a %u", str(HOME / "files")).stdout.split() == ["700", "10001"]
    assert _run("docker", "exec", _container("server"), "id", "-u").stdout.strip() == "10001"
    # Empty, so the real data can be loaded: the loader refuses anything else.
    assert _sql("SELECT count(*) FROM users") == "0"
    assert _request("/docs")[0] == _request("/openapi.json")[0] == 404
    status = kit.cm("status")
    assert kit.start[:12] in status and "đang chạy tốt" in status and "chưa có" in status

    filled = _run(
        "docker", "exec", "--interactive", "--env", f"TRIAL_USER_PASSWORD={PASSWORD}",
        _container("server"), "python", "-",
        input=(ROOT / "trial" / "fake_data.py").read_text(encoding="utf-8"),
    )
    assert "24 học sinh" in filled.stdout
    assert _can_sign_in()


def test_a_second_install_keeps_keys_and_data(kit) -> None:
    secrets, data = _run("cat", str(HOME / ".env")).stdout, _data()
    containers = _container("server"), _container("postgres")
    assert "giữ nguyên khóa" in kit.cm("install")
    assert (_run("cat", str(HOME / ".env")).stdout == secrets) is True
    assert _data() == data
    assert (_container("server"), _container("postgres")) == containers


def test_a_lost_env_file_is_never_replaced_by_new_keys(kit) -> None:
    _run("mv", str(HOME / ".env"), str(HOME / "env-aside"))
    try:
        assert "mất file" in kit.cm("install", ok=False)
        assert _run("test", "-e", str(HOME / ".env"), check=False).returncode != 0
    finally:
        _run("mv", str(HOME / "env-aside"), str(HOME / ".env"))
    assert _healthy()


def test_the_server_comes_back_after_a_restart_of_the_computer(kit) -> None:
    data = _data()
    _run(*shlex.split(RESTART_DOCKER))
    _wait_for(_healthy)
    assert _data() == data and _can_sign_in()


def test_nothing_is_reachable_from_outside(kit) -> None:
    containers = {name: _container(name) for name in ("server", "postgres")}
    details = {
        name: json.loads(_run("docker", "inspect", number).stdout)[0]["NetworkSettings"]
        for name, number in containers.items()
    }
    published = [
        (name, binding["HostIp"], binding["HostPort"])
        for name, detail in details.items()
        for bindings in detail["Ports"].values() for binding in bindings or []
    ]
    assert published == [("server", "127.0.0.1", "8000")]

    # Another machine: the default bridge of Docker, which is no network of this server.
    host = _run(
        "docker", "network", "inspect", "bridge",
        "--format", "{{(index .IPAM.Config 0).Gateway}}",
    ).stdout.strip()
    targets = [(host, 8000), (host, 5432)] + [
        (network["IPAddress"], port)
        for name, port in (("server", 8000), ("postgres", 5432))
        for network in details[name]["Networks"].values()
    ]
    assert len(targets) == 5
    probe = (
        "import socket,sys\n"
        f"for target in {targets!r}:\n"
        "    s = socket.socket(); s.settimeout(3)\n"
        "    print('open' if s.connect_ex(target) == 0 else 'closed')\n"
    )
    outside = _run(
        "docker", "run", "--rm", f"centermanager-server:{kit.start}", "python", "-c", probe
    )
    assert outside.stdout.split() == ["closed"] * 5
    # The same probe does find an open port, so "closed" above means something.
    inside = _run("docker", "exec", _container("server"), "python", "-c", probe)
    assert "open" in inside.stdout.split()


def run_files_command_of_the_guide() -> None:
    guide = (ROOT / "docs" / "MIGRATE_FILES_VI.md").read_text(encoding="utf-8")
    block, = re.findall(r"```\n(sudo docker run .*?)```", guide, re.S)
    command = block.replace("sudo ", "").replace("~/chuyen-file", "/tmp/chuyen-file")
    _run("mkdir", "-p", "/tmp/chuyen-file/may-1/Attachment",
         "/tmp/chuyen-file/bao-cao")
    _run("chown", "10001", "/tmp/chuyen-file/bao-cao")
    try:
        done = _run("bash", "-c", command, check=False)
        assert "COMPLETE" in done.stdout and done.returncode == 0, done.stdout + done.stderr
    finally:
        _run("rm", "-rf", "/tmp/chuyen-file")


def test_the_files_command_of_the_guide_runs(kit) -> None:
    run_files_command_of_the_guide()


@pytest.mark.parametrize("version", ["bad", "dead"])
def test_a_failed_update_returns_to_the_old_version(kit, version) -> None:
    data = _data()
    said = kit.cm("update", version, ok=False)
    assert "vẫn ở bản cũ" in said
    assert _healthy() and kit.running() == "start"
    assert _data() == data and _can_sign_in()
    assert _pending() == {}
    kit.cm("status")
    assert _images() == {kit.start}, "the image of the failed version is gone"


def _interrupted_update(kit, signal: str) -> str:
    """Send a signal to cm.sh once the migration has destroyed data."""
    process = subprocess.Popen(
        [*SUDO, kit.script, "update", "slow"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )
    _wait_for(lambda: _pending().get("STAGE") == "changing")
    _wait_for(lambda: _sql("SELECT count(*) FROM students") == "0")
    assert not _healthy(), "nobody can save while the version changes"
    assert "chưa xong" in kit.cm("status", ok=False)
    script, = _run("pgrep", "-o", "-f", f"^(/usr/bin/)?bash {kit.script}").stdout.split()
    if signal != "INT":
        # A closed terminal: nothing can be written to it any more.
        process.stdout.close()
    _run("kill", f"-{signal}", script)
    if signal != "INT":
        process.wait(timeout=240)
        assert process.returncode != 0
        return ""
    said = process.communicate(timeout=240)[0]
    assert process.returncode != 0, said
    return said


@pytest.mark.parametrize("signal", ["INT", "HUP"])
def test_an_interrupted_update_returns_by_itself(kit, signal) -> None:
    data = _data()
    said = _interrupted_update(kit, signal)
    assert signal == "HUP" or ("bị ngắt" in said and "vẫn ở bản cũ" in said)
    assert _healthy() and kit.running() == "start"
    assert _data() == data and _pending() == {}


def test_after_a_power_cut_the_next_command_returns_to_the_old_version(kit) -> None:
    data = _data()
    _interrupted_update(kit, "KILL")
    # What a power cut also ends: the orphans of cm.sh and every container.
    _run("pkill", "-KILL", "-f", "docker compose --project-name centermanager", check=False)
    _run(*shlex.split(RESTART_DOCKER))
    _wait_for(lambda: _container("postgres") != "")
    assert _container("server") == "", "no server runs on half-changed data"
    assert "chưa xong" in kit.cm("start")
    assert _healthy() and kit.running() == "start"
    assert _data() == data and _pending() == {}
    leftover = _run("docker", "ps", "--all", "--quiet", "--filter", PROJECT).stdout.split()
    assert len(leftover) == 2


def test_an_unknown_version_changes_nothing(kit) -> None:
    server = _container("server")
    for name in ("no-such-tag", "0123456789ab", "main", "--help"):
        assert "Chưa thay đổi gì" in kit.cm("update", name, ok=False)
    assert "Không có bản liền trước" in kit.cm("rollback", ok=False)
    assert _container("server") == server


def test_update_and_rollback_without_a_schema_change_keep_all_data(kit) -> None:
    data = _data()
    kit.cm("update", kit.versions["code"][:10])
    assert _healthy() and kit.running() == "code" and _data() == data
    assert _images() == {kit.start, kit.versions["code"]}
    status = kit.cm("status")
    assert "1.0.1" in status and "chưa có" not in status

    _sql("UPDATE students SET notes = 'saved after the update' WHERE id = 1")
    data = _data()
    said = kit.cm("rollback")
    assert "được giữ nguyên" in said
    assert _healthy() and kit.running() == "start" and _data() == data


def test_a_version_that_was_already_opened_is_kept_after_an_interruption(kit) -> None:
    kit.cm("update", "code")
    _sql("UPDATE students SET notes = 'saved in the new version' WHERE id = 2")
    data = _data()
    dump = max(_dumps())
    _run("tee", str(HOME / "pending"), input=(
        f"STAGE=switched\nOPERATION=update\nFROM={kit.start}\nTO={kit.versions['code']}\n"
        f"DUMP={HOME}/backups/{dump}\nFROM_SCHEMA={SCHEMA_HEAD}\n"
    ))
    assert "Đã hoàn tất" in kit.cm("start")
    assert kit.running() == "code" and _data() == data and _pending() == {}
    kit.cm("rollback")
    assert kit.running() == "start" and _data() == data


def test_what_an_interruption_leaves_is_undone_as_far_as_it_was_changed(kit) -> None:
    data, dump = _data(), max(_dumps())  # of the rollback just now, so with the same data

    def interrupted(stage: str) -> None:
        _sql("UPDATE students SET notes = 'after the dump' WHERE id = 3")
        _run("docker", "rm", "--force", _container("server"))
        _run("tee", str(HOME / "pending"), input=(
            f"STAGE={stage}\nOPERATION=update\nFROM={kit.start}\nTO={kit.versions['bad']}\n"
            f"DUMP={HOME}/backups/{dump}\nFROM_SCHEMA={SCHEMA_HEAD}\n"
        ))

    # The new version was open but cannot run any more: back, and what it held is kept.
    interrupted("switched")
    assert "với dữ liệu như trước" in kit.cm("start")
    assert kit.running() == "start" and _data() == data and _pending() == {}
    assert dump.replace(".dump", "-moi.dump") in _dumps()
    # Nothing was changed yet, so nothing is restored.
    interrupted("stopped")
    kept = _data()
    kit.cm("start")
    assert kit.running() == "start" and _data() == kept != data and _pending() == {}


def test_rollback_over_a_schema_change_asks_and_restores(kit) -> None:
    before = _data()
    kit.cm("update", "schema")
    assert _healthy() and kit.running() == "schema" and _can_sign_in()
    assert _sql("SELECT count(probe) FROM classes") == "0"
    _sql("UPDATE students SET notes = 'typed after the update'")
    after, dumps = _data(), _dumps()

    for answer in ("", "co\n", "khoi phuc\n"):
        said = kit.cm("rollback", ok=False, answer=answer)
        assert "SẼ MẤT" in said and "Đã hủy" in said
    assert kit.running() == "schema" and _data() == after and _dumps() == dumps

    said = kit.cm("rollback", answer="KHOI PHUC\n")
    assert _healthy() and kit.running() == "start" and _data() == before and _can_sign_in()
    # What was typed after the update is not in use any more, but it is not gone either.
    kept = said.split("được giữ ở ")[1].split()[0]
    assert _run("test", "-s", kept).returncode == 0
    assert "Không có bản liền trước" in kit.cm("rollback", ok=False)


def test_a_file_in_compose_d_adds_a_service_that_cannot_see_the_database(kit) -> None:
    _run("tee", str(HOME / "compose.d" / "tunnel.yml"), input=(
        "services:\n  tunnel:\n    image: postgres:16\n    command: [sleep, infinity]\n"
        "    init: true\n    networks: [edge]\n"
    ))
    try:
        kit.cm("start")
        reach = "getent hosts {} >/dev/null && echo yes || echo no"
        assert [
            _run("docker", "exec", _container("tunnel"), "sh", "-c", reach.format(name)).stdout
            for name in ("server", "postgres")
        ] == ["yes\n", "no\n"]
    finally:
        _run("docker", "rm", "--force", _container("tunnel"))
        _run("rm", str(HOME / "compose.d" / "tunnel.yml"))


def test_stop_and_start(kit) -> None:
    data = _data()
    kit.cm("stop")
    assert not _healthy()
    assert "ĐANG DỪNG" in kit.cm("status", ok=False)
    _run(*shlex.split(RESTART_DOCKER))
    assert not _container("server"), "a stopped server stays stopped"
    kit.cm("start")
    assert _healthy() and _data() == data


def test_no_secret_is_in_any_log_or_image(kit) -> None:
    kit.cm("logs")
    lines = _run("cat", str(HOME / ".env")).stdout.splitlines()
    values = [
        line.partition("=")[2] for line in lines
        if line.startswith(("CM_DATABASE_PASSWORD=", "CM_JWT_SECRET="))
    ]
    assert [len(value) for value in values] == [64, 64] and values[0] != values[1]
    places = {
        "output of cm.sh": kit.said,
        "logs": _run("sh", "-c", f"cat {HOME}/logs/*").stdout,
        "state": _run("cat", str(HOME / "state")).stdout,
    }
    for service in ("server", "postgres"):
        done = _run("docker", "logs", _container(service))
        places[f"log of {service}"] = done.stdout + done.stderr
    image = f"centermanager-server:{kit.start}"
    places["image"] = _run("docker", "image", "inspect", image).stdout
    places["history"] = _run("docker", "history", "--no-trunc", image).stdout
    # Only names of places reach the report of a failed test, never a value.
    leaks = [place for place, content in places.items() if any(v in content for v in values)]
    assert leaks == []
    assert not [place for place in ("image", "history") if "postgresql" in places[place]]

    search = "cat > /tmp/v; ! grep -rlFf /tmp/v /opt /srv /home /etc"
    _run("docker", "run", "--rm", "--interactive", image, "sh", "-c", search,
         input="\n".join(values))
    in_clone = _run("grep", "-rlFf", "-", str(kit.clone), check=False, input="\n".join(values))
    assert in_clone.stdout == "" and in_clone.returncode == 1
