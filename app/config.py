"""Settings from the environment (Compose/.env). Everything that differs between one installation and another.

Every function re-reads the environment on each call (tests set values with monkeypatch).
Defaults are meant for a foreign installation (safe): login on, MCP off, update check on.
An installation behind its own network boundary sets METR_LOGIN=off and METR_MCP_NO_TOKEN=on (see README).
Switches understand on/off, true/false, yes/no, 1/0.
"""
import os
import re

_YES = {"1", "true", "yes", "on"}
_NO = {"0", "false", "no", "off"}


def _toggle(name: str, defaultValue: bool) -> bool:
    v = os.environ.get(name, "").strip().lower()
    if v in _YES:
        return True
    if v in _NO:
        return False
    return defaultValue


def version() -> str:
    """Version number (semver) from the build argument VERSION (METR_BUILD_VERSION in the image); 0.0.0-dev if unset."""
    return os.environ.get("METR_BUILD_VERSION", "").strip() or "0.0.0-dev"


def base_url() -> str:
    """Address of the UI for links (e.g. from agents to the human). Default: http://localhost:<PORT>."""
    u = os.environ.get("METR_BASE_URL", "").strip()
    return (u or f"http://localhost:{os.environ.get('METR_PORT', '8095')}").rstrip("/")


def timezone() -> str:
    return os.environ.get("METR_TIMEZONE", "").strip() or "Europe/Berlin"


def login_enabled() -> bool:
    return _toggle("METR_LOGIN", True)


def mcp_no_token() -> bool:
    """MCP always on and without access key (only behind a network boundary). Otherwise the setting in the UI decides."""
    return _toggle("METR_MCP_NO_TOKEN", False)


def mcp_hosts() -> list[str]:
    """Allowed Host headers on MCP when it runs without a key (protection against DNS rebinding)."""
    raw = os.environ.get("METR_MCP_HOSTS", "") + "," + os.environ.get("METR_MCP_EXTRA_HOSTS", "")
    hosts = [h.strip() for h in raw.split(",") if h.strip()]
    m = re.match(r"^https?://([^/]+)", base_url())
    if m:
        hosts.append(m.group(1))
    p = os.environ.get("METR_PORT", "8095")
    return sorted(set(hosts + [f"127.0.0.1:{p}", f"localhost:{p}"]))


def update_check() -> bool:
    return _toggle("METR_UPDATE_CHECK", True)


def update_repo() -> str:
    """GitHub repository in the format owner/name; empty = no check possible."""
    r = os.environ.get("METR_UPDATE_REPO", "").strip()
    # Owner as on GitHub (letters, digits, hyphen), name without a leading dot (no "..")
    return r if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-]{0,38}/[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,99}", r) else ""


def update_api() -> str:
    """Base of the releases API (changeable only for tests; otherwise GitHub)."""
    return os.environ.get("METR_UPDATE_API_URL", "").strip().rstrip("/") or "https://api.github.com"


def updater_url() -> str:
    return os.environ.get("METR_UPDATER_URL", "").strip().rstrip("/")


def updater_token() -> str:
    return os.environ.get("METR_UPDATER_TOKEN", "").strip()


def ingest_address() -> str:
    """Address in the example URL of the HTTP input (what a device calls)."""
    a = os.environ.get("METR_INGEST_URL", "").strip()
    if a:
        return a.rstrip("/")
    m = re.match(r"^(https?)://([^/:]+)", base_url())
    host = m.group(2) if m else "localhost"
    port = os.environ.get("METR_INGEST_PORT", "").strip()
    return f"http://{host}:{port}" if port else base_url()


def ingest_port() -> int | None:
    """Dedicated port only for /ingest/* (directly on the container, without reverse proxy). Unset: no dedicated port."""
    p = os.environ.get("METR_INGEST_PORT_INTERNAL", "").strip()
    return int(p) if p.isdigit() and 0 < int(p) < 65536 else None


def ingest_default_ips() -> list[str]:
    """Default for the allowed senders of a new HTTP source (empty = every source needs its own list)."""
    return [x.strip() for x in os.environ.get("METR_INGEST_DEFAULT_IPS", "").split(",") if x.strip()]


def ingest_proxies() -> set[str]:
    return {p.strip() for p in os.environ.get("METR_INGEST_PROXIES", "127.0.0.1,::1").split(",") if p.strip()}


def mcp_allowed() -> bool:
    """METR_MCP_ENABLED=off turns /mcp off completely (including the setting in the UI); default: on."""
    return _toggle("METR_MCP_ENABLED", True)


# ---------- Home Assistant (Add-on) ----------
def ha_supervisor() -> bool:
    """Add-on: create the Home Assistant source automatically through the Supervisor (SUPERVISOR_TOKEN)."""
    return _toggle("METR_HA_SUPERVISOR", False)


def ingress_enabled() -> bool:
    """Add-on with ingress: requests from the Supervisor ingress proxy count as logged in (user from HA)."""
    return _toggle("METR_INGRESS", False)


def ingress_proxies() -> set[str]:
    """Sender addresses whose X-Remote-User-* headers are trusted (Supervisor: 172.30.32.2)."""
    return {p.strip() for p in os.environ.get("METR_INGRESS_PROXY", "172.30.32.2").split(",") if p.strip()}
