"""Zugangsdaten verschlüsseln (Fernet). Der Schlüssel steht außerhalb der DB: in METR_SECRET_KEY (.env, Paket) oder als
Datei (Modus 600) unter METR_SECRET_KEY_FILE (Home-Assistant-Add-on, ältere Installationen)."""
import os
import stat
import sys
from cryptography.fernet import Fernet, InvalidToken

STANDARD_PFAD = "/geheim/schluessel"


class SchluesselFehlt(RuntimeError):
    pass


def _pfad() -> str:
    return os.environ.get("METR_SECRET_KEY_FILE", STANDARD_PFAD)


def _fernet() -> Fernet:
    direkt = os.environ.get("METR_SECRET_KEY", "").strip()
    if direkt:
        try:
            return Fernet(direkt.encode())
        except ValueError as e:
            raise SchluesselFehlt("METR_SECRET_KEY is not a valid key (44 characters, URL-safe Base64)") from e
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
    if os.environ.get("METR_SECRET_KEY", "").strip():
        return True   # key from .env: protected like the other secrets in .env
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
    if len(sys.argv) == 2 and sys.argv[1] == "new-key":
        print(Fernet.generate_key().decode())   # for METR_SECRET_KEY in .env
    elif len(sys.argv) == 3 and sys.argv[1] == "neu":
        neu(sys.argv[2])
        print("Schlüssel angelegt (Modus 600)")
    else:
        print("Usage: python -m app.geheim new-key | neu <path>", file=sys.stderr)
        sys.exit(2)
