"""Einstellungen aus der Umgebung (Compose/.env). Alles, was eine Installation von einer anderen unterscheidet.

Jede Funktion liest die Umgebung bei jedem Aufruf neu (Tests setzen Werte mit monkeypatch).
Standardwerte gelten für eine fremde Installation (sicher): Login an, MCP aus, Update-Prüfung an.
Eine Installation hinter einer eigenen Netzgrenze setzt METR_LOGIN=off und METR_MCP_NO_TOKEN=on (siehe README).
Schalter verstehen on/off, true/false, yes/no, 1/0 (und aus älteren Installationen an/aus, ja/nein).
"""
import os
import re

_JA = {"1", "ja", "an", "true", "yes", "on"}
_NEIN = {"0", "nein", "aus", "false", "no", "off"}


def _schalter(name: str, standard: bool) -> bool:
    v = os.environ.get(name, "").strip().lower()
    if v in _JA:
        return True
    if v in _NEIN:
        return False
    return standard


def version() -> str:
    """Versionsnummer (Semver) aus dem Build-Argument VERSION (METR_BUILD_VERSION im Image); ohne Angabe 0.0.0-dev."""
    return os.environ.get("METR_BUILD_VERSION", "").strip() or "0.0.0-dev"


def basis_url() -> str:
    """Adresse der Oberfläche für Links (z. B. von Agenten an den Menschen). Ohne Angabe: http://localhost:<PORT>."""
    u = os.environ.get("METR_BASE_URL", "").strip()
    return (u or f"http://localhost:{os.environ.get('METR_PORT', '8095')}").rstrip("/")


def zeitzone() -> str:
    return os.environ.get("METR_TIMEZONE", "").strip() or "Europe/Berlin"


def login_an() -> bool:
    return _schalter("METR_LOGIN", True)


def mcp_ohne_token() -> bool:
    """MCP immer an und ohne Zugangsschlüssel (nur hinter einer Netzgrenze). Sonst entscheidet die Einstellung in der Oberfläche."""
    return _schalter("METR_MCP_NO_TOKEN", False)


def mcp_hosts() -> list[str]:
    """Erlaubte Host-Kopfzeilen am MCP, wenn er ohne Schlüssel läuft (Schutz gegen DNS-Rebinding)."""
    roh = os.environ.get("METR_MCP_HOSTS", "") + "," + os.environ.get("METR_MCP_EXTRA_HOSTS", "")
    hosts = [h.strip() for h in roh.split(",") if h.strip()]
    m = re.match(r"^https?://([^/]+)", basis_url())
    if m:
        hosts.append(m.group(1))
    p = os.environ.get("METR_PORT", "8095")
    return sorted(set(hosts + [f"127.0.0.1:{p}", f"localhost:{p}"]))


def update_pruefen() -> bool:
    return _schalter("METR_UPDATE_CHECK", True)


def update_repo() -> str:
    """GitHub-Repository im Format besitzer/name; leer = keine Prüfung möglich."""
    r = os.environ.get("METR_UPDATE_REPO", "").strip()
    # Besitzer wie bei GitHub (Buchstaben, Ziffern, Bindestrich), Name ohne führenden Punkt (kein "..")
    return r if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-]{0,38}/[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,99}", r) else ""


def update_api() -> str:
    """Basis der Releases-API (nur für Tests änderbar; sonst GitHub)."""
    return os.environ.get("METR_UPDATE_API_URL", "").strip().rstrip("/") or "https://api.github.com"


def updater_url() -> str:
    return os.environ.get("METR_UPDATER_URL", "").strip().rstrip("/")


def updater_token() -> str:
    return os.environ.get("METR_UPDATER_TOKEN", "").strip()


def eingang_adresse() -> str:
    """Adresse in der Beispiel-URL des HTTP-Eingangs (was ein Gerät aufruft)."""
    a = os.environ.get("METR_INGEST_URL", "").strip()
    if a:
        return a.rstrip("/")
    m = re.match(r"^(https?)://([^/:]+)", basis_url())
    host = m.group(2) if m else "localhost"
    port = os.environ.get("METR_INGEST_PORT", "").strip()
    return f"http://{host}:{port}" if port else basis_url()


def eingang_port() -> int | None:
    """Eigener Port nur für /eingang/* (direkt am Container, ohne Reverse-Proxy). Ohne Angabe: kein eigener Port."""
    p = os.environ.get("METR_INGEST_PORT_INTERNAL", "").strip()
    return int(p) if p.isdigit() and 0 < int(p) < 65536 else None


def eingang_standard_ips() -> list[str]:
    """Vorbelegung der erlaubten Absender einer neuen HTTP-Quelle (leer = jede Quelle braucht eine eigene Liste)."""
    return [x.strip() for x in os.environ.get("METR_INGEST_DEFAULT_IPS", "").split(",") if x.strip()]


def eingang_proxies() -> set[str]:
    return {p.strip() for p in os.environ.get("METR_INGEST_PROXIES", "127.0.0.1,::1").split(",") if p.strip()}


def mcp_erlaubt() -> bool:
    """METR_MCP_ENABLED=off schaltet /mcp ganz ab (auch die Einstellung in der Oberfläche); Standard: an."""
    return _schalter("METR_MCP_ENABLED", True)


# ---------- Home Assistant (Add-on) ----------
def ha_supervisor() -> bool:
    """Add-on: Quelle Home Assistant über den Supervisor (SUPERVISOR_TOKEN) automatisch anlegen."""
    return _schalter("METR_HA_SUPERVISOR", False)


def ingress_an() -> bool:
    """Add-on mit Ingress: Anfragen vom Ingress-Proxy des Supervisors gelten als angemeldet (Benutzer aus HA)."""
    return _schalter("METR_INGRESS", False)


def ingress_proxies() -> set[str]:
    """Absender-Adressen, denen die Kopfzeilen X-Remote-User-* geglaubt werden (Supervisor: 172.30.32.2)."""
    return {p.strip() for p in os.environ.get("METR_INGRESS_PROXY", "172.30.32.2").split(",") if p.strip()}
