"""Where cm.sh puts the data: space, file system, a partition that is not there (#111)."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

import test_deploy_server as base
from test_deploy_server import CONFIG, HOME, RESTART_DOCKER, _healthy, _run

PARTITION = Path("/mnt/cm-test-partition")
FOLDER = PARTITION / "centermanager"
SYSTEMD = Path("/run/systemd/system").is_dir()


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    base._require_clean_computer()
    assert not PARTITION.exists()
    folder = tmp_path_factory.mktemp("disk")
    kit = base.Kit(folder)
    kit.publish("code", "1.0.1")
    _run("mkdir", str(PARTITION))
    yield kit
    base._remove_server(kit)
    _run("umount", str(PARTITION), check=False)
    _run("rmdir", str(PARTITION))


def _mount(image: Path, kind: str | None = None) -> None:
    """The file as a partition; new if ``kind`` is given. It takes no real space."""
    if kind:
        _run("truncate", "--size", "12G", str(image))
        _run(f"mkfs.{kind}", str(image))
    _run("mount", "-o", "loop", str(image), str(PARTITION))


def _with_little_space(kit, tmp_path: Path, place: str, *command: str, ok: bool = False) -> str:
    """cm.sh on a computer whose ``df`` reports 9 GB for one folder."""
    fake = tmp_path / "df"
    fake.write_text(
        f'#!/bin/sh\nfor last; do :; done\n'
        f'[ "$last" = "{place}" ] && printf "Avail\\n%s\\n" $((9 * 1024 * 1024)) && exit\n'
        'exec /usr/bin/df "$@"\n'
    )
    fake.chmod(0o755)
    done = _run(
        "env", f"PATH={tmp_path}:{os.environ['PATH']}", kit.script, *command, check=False
    )
    assert (done.returncode == 0) == ok, done.stdout + done.stderr
    return done.stdout + done.stderr


def _docker_folder() -> str:
    details = _run("docker", "info", "--format", "{{.DockerRootDir}} {{.DriverStatus}}").stdout
    in_containerd = "io.containerd.snapshotter" in details
    return "/var/lib/containerd" if in_containerd else details.split()[0]


def _nothing_was_installed() -> bool:
    return not (CONFIG.exists() or HOME.exists() or base._images())


@pytest.mark.parametrize("place", ["data", "docker"])
def test_too_little_space_stops_the_install_before_any_change(kit, tmp_path, place) -> None:
    folder = "/srv" if place == "data" else _docker_folder()
    if not Path(folder).exists():
        folder = "/var/lib"
    said = _with_little_space(kit, tmp_path, folder, "install")
    assert "không đủ chỗ" in said and "còn 9 GB, cần ít nhất 10 GB" in said
    assert _nothing_was_installed()


def test_a_windows_partition_is_refused(kit, tmp_path) -> None:
    _mount(tmp_path / "windows.img", "vfat")
    try:
        said = kit.cm("install", str(FOLDER), ok=False)
        assert "vfat" in said and "ext4" in said
        assert _nothing_was_installed() and list(PARTITION.iterdir()) == []
    finally:
        _run("umount", str(PARTITION))


def test_an_unusable_folder_is_refused(kit) -> None:
    for folder in ("data", "/", "/srv/../etc", "/srv/hai từ", "/usr"):
        kit.cm("install", folder, ok=False)
    assert "đang có file khác" in kit.cm("install", "/usr", ok=False)
    assert _nothing_was_installed()


@pytest.fixture(scope="module")
def partition(kit, tmp_path_factory) -> Path:
    """An ext4 partition on which the server is installed."""
    image = tmp_path_factory.mktemp("partition") / "data.img"
    _mount(image, "ext4")
    kit.cm("install", str(FOLDER))
    return image


def test_later_commands_remember_the_chosen_folder(kit, partition) -> None:
    assert _healthy() and not HOME.exists()
    assert str(FOLDER) in kit.cm("status")
    kit.cm("stop")
    kit.cm("start")
    kit.cm("install")
    assert "đã được cài ở" in kit.cm("install", "/srv/other", ok=False)
    assert _healthy() and not HOME.exists() and not Path("/srv/other").exists()


def test_the_files_command_of_the_guide_finds_the_chosen_folder(kit, partition) -> None:
    base.run_files_command_of_the_guide()
    assert not HOME.exists()


def test_little_space_stops_an_update_and_warns_in_status(kit, partition, tmp_path) -> None:
    before = base._container("server")
    said = _with_little_space(kit, tmp_path, str(FOLDER), "update", "code")
    assert "Chưa thay đổi gì" in said
    assert base._container("server") == before and base._images() == {kit.start}
    assert "CẢNH BÁO" in _with_little_space(kit, tmp_path, str(FOLDER), "status", ok=True)
    assert "CẢNH BÁO" not in kit.cm("status")


def test_the_server_never_runs_without_its_partition(kit, partition) -> None:
    keys = _run("sha256sum", str(FOLDER / ".env")).stdout
    if SYSTEMD:
        _run("systemctl", "stop", "docker.socket", "docker")
        _run("umount", str(PARTITION))
        _run("systemctl", "start", "docker")
    else:
        # Docker has to be down while the partition goes.
        _run("umount", "--lazy", str(PARTITION))
        _run(*shlex.split(RESTART_DOCKER))

    assert base._container("server") == base._container("postgres") == ""
    for command in ("status", "start", "install", "stop", "backup now", "restore latest"):
        said = kit.cm(*command.split(), ok=False)
        assert "chưa được gắn" in said and "Dữ liệu không mất" in said
    assert not _healthy() and list(PARTITION.iterdir()) == [], "no empty folder was made"

    _mount(partition)
    kit.cm("start")
    assert _healthy() and _run("sha256sum", str(FOLDER / ".env")).stdout == keys


@pytest.mark.skipif(not SYSTEMD, reason="needs systemd")
def test_the_computer_is_kept_awake_only_if_the_person_agrees(kit, partition) -> None:
    def sleep() -> str:
        return _run("systemctl", "is-enabled", "sleep.target", check=False).stdout.strip()

    settings = Path("/etc/systemd/logind.conf.d/centermanager.conf")
    before = sleep()
    assert before != "masked"
    try:
        for answer in ("", "k\n"):
            assert "có thể ngủ" in kit.cm("install", answer=answer)
            assert sleep() == before and not settings.exists()
        assert "Đã tắt chế độ ngủ" in kit.cm("install", answer="C\n")
        assert sleep() == "masked" and settings.exists()
        assert "có thể ngủ" not in kit.cm("install")
    finally:
        _run("systemctl", "unmask", *(
            f"{name}.target" for name in ("sleep", "suspend", "hibernate", "hybrid-sleep")
        ))
        _run("rm", "-f", str(settings))
