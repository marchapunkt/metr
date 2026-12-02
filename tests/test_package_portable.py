"""Package without Bash: .env.example and docker-compose.yml with plain "docker compose" (CRLF .env, folder with spaces,
named volumes, profiles), install.ps1 (static checks; a real run in a PowerShell container when the image is there),
and the one-time .env migration of existing installations (deploy/migrate-env.py). Part of the suite paket."""
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys

import pytest

from conftest import PROJECT

D = os.environ.get("METR_TEST_DOCKER", "sudo -n docker").split()
PACKAGE = PROJECT / "package"
PWSH_IMAGE = os.environ.get("METR_TEST_PWSH_IMAGE", "mcr.microsoft.com/powershell:7.4-ubuntu-22.04")
FERNET = re.compile(r"^[A-Za-z0-9_-]{43}=$")
OLD_NAMES = re.compile(r"\b(ZEITZONE|SPRACHE|BASIS_URL|EINGANG_\w+|SICHERUNG_\w+|\w+_PASSWORT|UPDATE_PRUEFEN|MCP_OHNE_TOKEN|"
                       r"INSTALL_DIRECTORY|USER_ID|GROUP_ID|MQTT_KEY|MQTTSTAT_\w+)\b")


def docker_ok() -> bool:
    try:
        return subprocess.run([*D, "compose", "version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def filled_env(profiles="db,updater", extra=None) -> dict:
    text = (PACKAGE / ".env.example").read_text(encoding="utf-8")
    text = text.replace("marchapunkt", "example").replace("metr", "metr-test")
    values = {"COMPOSE_PROFILES": profiles, "METR_SECRET_KEY": "A" * 43 + "=", "METR_DB_PASSWORD": "dbpw0123456789",
             "METR_READER_PASSWORD": "rpw0123456789", "METR_AGENT_PASSWORD": "apw0123456789",
             "METR_UPDATER_TOKEN": "t" * 48, **(extra or {})}
    table_rows = []
    for z in text.splitlines():
        k = z.split("=", 1)[0]
        table_rows.append(f"{k}={values[k]}" if k in values and not z.startswith("#") else z)
    return {"text": "\r\n".join(table_rows) + "\r\n", "values": values}


def compose_config(folder: pathlib.Path) -> dict:
    # the shell environment wins over .env in Compose: keep METR_* and COMPOSE_* of the caller (CI sets some) out
    env = {k: v for k, v in os.environ.items() if not k.startswith(("METR_", "COMPOSE_"))}
    r = subprocess.run([*D, "compose", "--project-directory", str(folder), "config", "--format", "json"],
                       capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# ---------- configuration surface ----------
def test_no_old_variable_names_in_package():
    for f in ("docker-compose.yml", ".env.example", "install.sh", "install.ps1", "README.md", "README.de.md"):
        text = (PACKAGE / f).read_text(encoding="utf-8")
        assert not OLD_NAMES.search(text), (f, OLD_NAMES.search(text).group(0))
    for f in (PACKAGE / "docker-compose.yml", PACKAGE / ".env.example"):
        for z in f.read_text(encoding="utf-8").splitlines():
            if z.lstrip().startswith("#"):
                assert not re.search(r"[äöüÄÖÜß]", z), (f.name, z)   # comments in English


def test_switches_accept_english_values(monkeypatch):
    from app import config
    for v, expected in (("on", True), ("off", False), ("true", True), ("no", False)):
        monkeypatch.setenv("METR_LOGIN", v)
        assert config.login_enabled() is expected


def test_db_url_from_parts_keeps_any_password(monkeypatch):
    from psycopg.conninfo import conninfo_to_dict
    from app import db
    monkeypatch.delenv("METR_DB_URL", raising=False)
    monkeypatch.setenv("METR_DB_HOST", "db.example.org")
    monkeypatch.setenv("METR_DB_PASSWORD", "p@ss:w/rd ?#'\"x")
    d = conninfo_to_dict(db.url())
    assert d["host"] == "db.example.org" and d["password"] == "p@ss:w/rd ?#'\"x" and d["dbname"] == "mqtt"
    assert d["sslmode"] == "prefer" and db.external()
    assert "p@ss" not in db.target() and "p@ss" not in db.clean_error(RuntimeError("x p@ss:w/rd ?#'\"x y"))
    monkeypatch.setenv("METR_DB_HOST", "db")
    assert not db.external()


def test_secret_key_from_env(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    from app import secret
    monkeypatch.setenv("METR_SECRET_KEY_FILE", str(tmp_path / "missing"))
    monkeypatch.setenv("METR_SECRET_KEY", Fernet.generate_key().decode())
    assert secret.present() and secret.mode_ok()
    assert secret.decrypt(secret.encrypt("secret")) == "secret"
    monkeypatch.setenv("METR_SECRET_KEY", "broken")
    assert not secret.present()


# ---------- docker compose with a Windows-like .env ----------
@pytest.mark.skipif(not docker_ok(), reason="docker compose not available")
def test_compose_with_crlf_env_and_spaces(tmp_path):
    folder = tmp_path / "My Documents" / "metr test"
    folder.mkdir(parents=True)
    shutil.copy(PACKAGE / "docker-compose.yml", folder)
    e = filled_env()
    (folder / ".env").write_bytes(e["text"].encode())
    c = compose_config(folder)
    s = c["services"]
    assert set(s) == {"db", "collector", "app", "backup", "updater"}
    app = s["app"]["environment"]
    assert app["METR_DB_PASSWORD"] == e["values"]["METR_DB_PASSWORD"]          # no \r from the CRLF file
    assert app["METR_SECRET_KEY"] == e["values"]["METR_SECRET_KEY"] and app["METR_LOGIN"] == "on"
    assert app["METR_DB_HOST"] == "db" and s["db"]["environment"]["POSTGRES_PASSWORD"] == e["values"]["METR_DB_PASSWORD"]
    # only named volumes for data and backups; the updater sees this folder as /install
    assert [v["type"] for v in s["db"]["volumes"]] == ["volume"] and [v["type"] for v in s["backup"]["volumes"]] == ["volume"]
    assert {"collector", "app"}.isdisjoint({k for k, v in s.items() if v.get("volumes")})
    upd = {v["target"]: v for v in s["updater"]["volumes"]}
    assert upd["/install"]["source"] == str(folder) and upd["/install"]["read_only"]


@pytest.mark.skipif(not docker_ok(), reason="docker compose not available")
def test_compose_own_database_server_without_db_service(tmp_path):
    shutil.copy(PACKAGE / "docker-compose.yml", tmp_path)
    e = filled_env(profiles="updater", extra={"METR_DB_HOST": "db.example.org", "METR_DB_SSLMODE": "require"})
    (tmp_path / ".env").write_text(e["text"].replace("\r\n", "\n"))
    s = compose_config(tmp_path)["services"]
    assert "db" not in s and s["app"]["environment"]["METR_DB_HOST"] == "db.example.org"
    assert s["app"]["depends_on"]["db"]["required"] is False


# ---------- install.ps1 ----------
def test_install_ps1_is_plain_ascii_and_powershell_5_safe():
    raw = (PACKAGE / "install.ps1").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and all(b < 128 for b in raw)   # PowerShell 5.1 reads BOM-less files as ANSI
    text = raw.decode()
    assert "-EncodedCommand" not in text and "Invoke-Expression" not in text and "iex " not in text
    assert "UTF8Encoding($false)" in text and '-join "`n"' in text                 # .env: UTF-8 without BOM, LF
    assert "2>&1 | Out-Null" in text and "$ErrorActionPreference = 'Continue'" in text   # native stderr is no error in 5.1
    keys = set(re.findall(r'"(METR_[A-Z_]+|COMPOSE_[A-Z_]+)=', text)) | set(re.findall(r"'(METR_[A-Z_]+)=", text))
    sh = set(re.findall(r"^(METR_[A-Z_]+|COMPOSE_[A-Z_]+)=", (PACKAGE / "install.sh").read_text(), re.M))
    # same settings as install.sh, except the Linux-only host folder, its owner and the host path
    assert keys == sh - {"METR_INSTALL_DIR", "METR_UID", "METR_GID"}, (keys ^ sh)


def test_install_ps1_failure_after_setup_explains_how_to_go_on():
    """A failed pull/up leaves .env behind, and a second run refuses to start: the error must say what to do instead."""
    text = (PACKAGE / "install.ps1").read_text()
    for step in ("docker compose pull failed", "docker compose up -d failed", "The web interface does not answer yet"):
        assert re.search(r"Stop-After-Setup .{0,3}" + step, text), step
    assert "Do not run this script again" in text and "docker compose up -d" in text.split("function Stop-After-Setup")[1][:600]


def test_readme_documents_docker_desktop_sender_address():
    """Docker Desktop shows every sender as the gateway address; both READMEs must tell how to allow it."""
    for name in ("README.md", "README.de.md"):
        assert "172.16.0.0/12" in (PACKAGE / name).read_text(), name


def pwsh_available() -> bool:
    try:
        return subprocess.run([*D, "image", "inspect", PWSH_IMAGE], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$*" in
  "compose version --short") echo "${FAKE_COMPOSE:-2.29.1}" ;;
esac
exit 0
"""


def run_pwsh(tmp_path, *args, compose="2.29.1"):
    fake = tmp_path / "fake"
    fake.mkdir(exist_ok=True)
    (fake / "docker").write_text(FAKE_DOCKER)
    (fake / "docker").chmod(0o755)
    work = tmp_path / "work dir"
    work.mkdir(exist_ok=True)
    os.chmod(tmp_path, 0o777); os.chmod(work, 0o777); os.chmod(fake, 0o755)
    cmd = [*D, "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{PACKAGE}:/src:ro", "-v", f"{fake}:/fake:ro", "-v", f"{work}:/work dir",
           "-e", "PATH=/fake:/opt/microsoft/powershell/7:/usr/bin:/bin", "-e", "HOME=/work dir",
           "-e", "FAKE_LOG=/work dir/docker.log", "-e", f"FAKE_COMPOSE={compose}",
           PWSH_IMAGE, "pwsh", "-NoProfile", "-NonInteractive", "-File", "/src/install.ps1", *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=180), work


@pytest.mark.skipif(not pwsh_available(), reason=f"PowerShell image {PWSH_IMAGE} not present (docker pull it to run)")
def test_install_ps1_real_run(tmp_path):
    r, work = run_pwsh(tmp_path, "-Dir", "/work dir/My METR", "-Source", "/src", "-Project", "metr-test",
                       "-Start", "no", "-Language", "de", "-Port", "9095")
    assert r.returncode == 0, r.stdout + r.stderr
    folder = work / "My METR"
    raw = (folder / ".env").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
    env = dict(z.split("=", 1) for z in raw.decode().splitlines() if z and not z.startswith("#"))
    assert env["COMPOSE_PROJECT_NAME"] == "metr-test" and env["COMPOSE_PROFILES"] == "db,updater"
    assert env["METR_PORT"] == "9095" and env["METR_LANGUAGE"] == "de" and env["METR_BACKUP_VOLUME"] == "backups"
    assert FERNET.match(env["METR_SECRET_KEY"]) and len(env["METR_UPDATER_TOKEN"]) == 80
    assert all(re.fullmatch(r"[A-Za-z0-9]{40}", env[k]) for k in ("METR_DB_PASSWORD", "METR_READER_PASSWORD", "METR_AGENT_PASSWORD"))
    assert stat.S_IMODE((folder / ".env").stat().st_mode) == 0o600
    assert (folder / "docker-compose.yml").read_bytes() == (PACKAGE / "docker-compose.yml").read_bytes()
    assert (folder / ".env.example").exists()
    log = (work / "docker.log").read_text().splitlines()
    assert log[:3] == ["info", "compose version --short", "compose pull"]
    # the generated .env works with the real docker compose
    if docker_ok():
        s = compose_config(folder)["services"]
        assert s["app"]["environment"]["METR_SECRET_KEY"] == env["METR_SECRET_KEY"]
    # a second run changes nothing
    before = raw
    r2, _ = run_pwsh(tmp_path, "-Dir", "/work dir/My METR", "-Source", "/src", "-Project", "metr-test", "-Start", "no")
    assert r2.returncode == 1 and "already an installation" in r2.stdout and (folder / ".env").read_bytes() == before


@pytest.mark.skipif(not pwsh_available(), reason=f"PowerShell image {PWSH_IMAGE} not present (docker pull it to run)")
def test_install_ps1_refuses_old_compose(tmp_path):
    r, work = run_pwsh(tmp_path, "-Dir", "/work dir/m", "-Source", "/src", "-Project", "metr-test", "-Start", "no",
                       compose="2.19.1")
    assert r.returncode == 1 and "2.20 or newer" in r.stdout
    assert not (work / "m" / ".env").exists()
