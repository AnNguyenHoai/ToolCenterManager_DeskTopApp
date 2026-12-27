"""`cm.sh check`: names what is wrong with the computer and changes nothing (#119)."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest

import test_deploy_server as base
from test_deploy_server import CONFIG, HOME, _run

PARTITION = Path("/mnt/cm-test-check")
# A computer on which everything is right. Each test spoils one thing.
FIT = {
    "getconf": "echo 64",
    "docker": (
        'case "$*" in\n'
        '  version*) echo 29.1.0 ;;\n'
        '  info*) echo "/var/lib [[Backing Filesystem extfs]]" ;;\n'
        '  "system df"*) printf "Images=1GB\\nBuild Cache=1.5GB\\n" ;;\n'
        'esac'
    ),
    "df": 'printf "Avail\\n%s\\n" $((40 * 1024 * 1024))',
    "findmnt": (
        'case "$*" in\n'
        '  *--fstab*) echo defaults ;;\n'
        '  *FSTYPE*) echo ext4 ;;\n'
        '  *TARGET*) echo /srv ;;\n'
        '  *SOURCE*) echo /dev/mapper/data ;;\n'
        'esac'
    ),
    "lsblk": 'printf "crypt\\npart\\ndisk\\n"',
    "timedatectl": "echo yes",
    "systemctl": 'case "$1 $3" in is-enabled*docker) ;; *) echo masked; exit 1 ;; esac',
    "apt-config": "echo \"ON='1'\"",
    "efibootmgr": 'printf "BootCurrent: 0002\\nBootOrder: 0002,0001\\n'
                  'Boot0001* Windows Boot Manager\\tHD(1)\\nBoot0002* ubuntu\\tHD(1)\\n"',
    "grub-editenv": "true",
    "ss": "true",
}


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    base._require_clean_computer()
    return base.Kit(tmp_path_factory.mktemp("check"))


def _files() -> str:
    """Everything cm.sh could reach, with times."""
    return _run(
        "sh", "-c", "ls -lA --time-style=full-iso /srv /etc /etc/systemd /mnt; "
        "docker ps --all --quiet; docker network ls; docker volume ls"
    ).stdout


def _check(
    kit, tmp_path: Path, menu: str = "menuentry 'Ubuntu' --class ubuntu {\n",
    ok: bool = True, folder: str = "", **changed: str,
) -> str:
    """The command on a computer of which the test plays the parts it looks at."""
    programs = tmp_path / "programs"
    programs.mkdir(exist_ok=True)
    for name, text in {**FIT, **{name.replace("_", "-"): t for name, t in changed.items()}}.items():
        (programs / name).write_text(f"#!/bin/sh\n{text}\n")
        (programs / name).chmod(0o755)
    grub, upgrade = tmp_path / "grub", tmp_path / "unattended-upgrade"
    grub.mkdir(exist_ok=True)
    (grub / "grub.cfg").write_text(menu)
    upgrade.write_text("")
    upgrade.chmod(0o755)
    release = tmp_path / "os-release"
    release.write_text('ID=ubuntu\nVERSION_ID="24.04"\n')
    # Files of the system are replaced for this one command only.
    inside = (
        "mkdir -p /run/cm-test && mount -t tmpfs none /run/cm-test"
        f" && mount --bind {grub} /boot/grub"
        f" && mount --bind {release} /etc/os-release"
        f" && exec env PATH={programs}:{os.environ['PATH']} {shlex.quote(kit.script)} check {folder}"
    )
    done = _run("unshare", "--mount", "sh", "-c", inside, check=False)
    said = done.stdout + done.stderr
    assert (done.returncode == 0) == ok, said
    assert "command not found" not in said and "No such file" not in said, said
    return said


@pytest.fixture(scope="module", autouse=True)
def _places():
    """Folders to mount over, where this computer does not have them."""
    made = [path for path in ("/boot/grub",) if not Path(path).exists()]
    for path in made:
        _run("mkdir", "-p", path)
    updater = Path("/usr/bin/unattended-upgrade")
    placed = not updater.exists()
    if placed:
        _run("install", "-m", "755", "/dev/null", str(updater))
    yield
    if placed:
        _run("rm", str(updater))
    for path in made:
        _run("rmdir", path)


def test_a_fit_computer_passes_and_nothing_is_changed(kit, tmp_path) -> None:
    before = _files()
    said = _check(kit, tmp_path)
    assert "CẦN SỬA" not in said and "NÊN XEM" not in said, said
    assert "Không có mục nào phải sửa, 0 mục" in said
    assert _files() == before and not HOME.exists() and not CONFIG.exists()


@pytest.mark.parametrize(("changed", "words"), [
    ({"docker": 'echo 27.5.1'}, "Cần Docker 28"),
    ({"docker": "exit 1"}, "Docker chưa chạy"),
    ({"df": 'printf "Avail\\n%s\\n" $((9 * 1024 * 1024))'}, "Còn 9 GB trống ở /var/lib"),
    ({"findmnt": 'case "$*" in *FSTYPE*) echo ntfs3 ;; *) echo /mnt/d ;; esac'}, "ntfs3"),
    ({"findmnt": 'case "$*" in *--fstab*) ;; *FSTYPE*) echo ext4 ;; *) echo /mnt/d ;; esac'},
     "không tự gắn khi bật máy"),
    ({"timedatectl": "echo no"}, "set-ntp true"),
    ({"apt_config": "echo \"ON='0'\""}, "unattended-upgrades"),
    ({"efibootmgr": 'printf "BootOrder: 0001,0002\\nBoot0001* Windows Boot Manager\\n"'},
     "vào Windows"),
    ({"menu": "menuentry 'Windows Boot Manager' {\n}\nmenuentry 'Ubuntu' {\n}\n"}, "vào Windows"),
    ({"ss": 'echo "tcp LISTEN 0 9 0.0.0.0:5432 0.0.0.0:* users:((\\"postgres\\",pid=1,fd=5))"'},
     "vào thẳng cổng"),
])
def test_what_must_be_repaired_is_named(kit, tmp_path, changed, words) -> None:
    said = _check(kit, tmp_path, ok=False, **changed)
    repairs = [line for line in said.splitlines() if "[CẦN SỬA]" in line]
    assert words in "\n".join(repairs), said
    assert "mục cần sửa trước khi dùng thật" in said


@pytest.mark.parametrize(("changed", "words"), [
    ({"docker": FIT["docker"].replace("1.5GB", "12.3GB")}, "sudo docker builder prune"),
    ({"lsblk": "echo part"}, "chưa được mã hóa"),
    ({"findmnt": FIT["findmnt"].replace("defaults", "noauto")}, "phải mở khóa"),
    ({"systemctl": 'case "$1 $3" in is-enabled*docker) ;; *) echo static ;; esac'}, "có thể ngủ"),
    ({"menu": "", "efibootmgr": "exit 1"}, "Không đọc được hệ điều hành mặc định"),
    ({"ss": 'echo "udp UNCONN 0 0 0.0.0.0:5353 0.0.0.0:* users:((\\"avahi-daemon\\",pid=1,fd=5))"; '
            'echo "tcp LISTEN 0 9 127.0.0.1:8000 0.0.0.0:*"; '
            'echo "tcp LISTEN 0 9 [::1]:631 [::]:*"; '
            'echo "udp UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:*"; '
            'echo "tcp LISTEN 0 9 [::]:22 [::]:* users:((\\"sshd\\",pid=1,fd=5))"'},
     "tcp 22 (sshd), udp 5353 (avahi-daemon)\n"),
])
def test_what_the_person_should_know_does_not_stop_anything(kit, tmp_path, changed, words) -> None:
    if "systemctl" in changed and not Path("/run/systemd/system").is_dir():
        pytest.skip("needs systemd")
    said = _check(kit, tmp_path, **changed)
    assert words in said and said.count("[NÊN XEM]") == 1, said


def test_the_real_computer_can_be_asked_too(kit) -> None:
    """No played parts: every program is called with arguments that it knows."""
    before = _files()
    said = kit.cm("check", ok=None)
    assert "Ubuntu" in said and "[ĐẠT]     Docker" in said and "Bộ nhớ đệm" in said
    assert "trên phân vùng" in said or "trên hệ tệp" in said
    assert "command not found" not in said and "syntax error" not in said
    assert "mục nên xem" in said and _files() == before
    kit.cm("check", "/a", "/b", ok=False)
    kit.cm("check", "data", ok=False)
