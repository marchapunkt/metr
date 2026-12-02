"""Zugangsdaten verschlüsseln (Fernet). Der Schlüssel liegt als Datei (Modus 600) außerhalb der DB."""
import os
import stat
import sys
from cryptography.fernet import Fernet, InvalidToken

STANDARD_PFAD = "/geheim/schluessel"


class SchluesselFehlt(RuntimeError):
    pass


def _pfad() -> str:
    return os.environ.get("MQTT_SCHLUESSEL", STANDARD_PFAD)


def _fernet() -> Fernet:
    pfad = _pfad()
    try:
        with open(pfad, "rb") as f:
            roh = f.read().strip()
    except OSError as e:
        raise SchluesselFehlt(f"Schlüsseldatei nicht lesbar: {pfad}") from e
    try:
        return Fernet(roh)
    except ValueError as e:
        raise SchluesselFehlt(f"Schlüsseldatei ungültig: {pfad}") from e


def modus_ok() -> bool:
    try:
        return stat.S_IMODE(os.stat(_pfad()).st_mode) & 0o077 == 0
    except OSError:
        return False


def vorhanden() -> bool:
    try:
        _fernet()
        return True
    except SchluesselFehlt:
        return False


def verschluesseln(text: str) -> bytes:
    return _fernet().encrypt(text.encode())


def entschluesseln(daten: bytes) -> str:
    try:
        return _fernet().decrypt(bytes(daten)).decode()
    except InvalidToken as e:
        raise SchluesselFehlt("Passwort mit diesem Schlüssel nicht entschlüsselbar") from e


def neu(pfad: str) -> None:
    """Legt eine neue Schlüsseldatei mit Modus 600 an; überschreibt nie."""
    fd = os.open(pfad, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(Fernet.generate_key())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "neu":
        neu(sys.argv[2])
        print("Schlüssel angelegt (Modus 600)")
    else:
        print("Aufruf: python -m app.geheim neu <pfad>", file=sys.stderr)
        sys.exit(2)
