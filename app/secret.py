"""Encrypt credentials (Fernet). The key lives outside the DB: in METR_SECRET_KEY (.env, package) or as a
file (mode 600) at METR_SECRET_KEY_FILE (Home Assistant add-on, older installations)."""
import os
import stat
import sys
from cryptography.fernet import Fernet, InvalidToken

DEFAULT_PATH = "/secret/key"


class KeyMissing(RuntimeError):
    pass


def _path() -> str:
    return os.environ.get("METR_SECRET_KEY_FILE", DEFAULT_PATH)


def _fernet() -> Fernet:
    direct = os.environ.get("METR_SECRET_KEY", "").strip()
    if direct:
        try:
            return Fernet(direct.encode())
        except ValueError as e:
            raise KeyMissing("METR_SECRET_KEY is not a valid key (44 characters, URL-safe Base64)") from e
    path = _path()
    try:
        with open(path, "rb") as f:
            raw = f.read().strip()
    except OSError as e:
        raise KeyMissing(f"key file not readable: {path}") from e
    try:
        return Fernet(raw)
    except ValueError as e:
        raise KeyMissing(f"key file invalid: {path}") from e


def mode_ok() -> bool:
    if os.environ.get("METR_SECRET_KEY", "").strip():
        return True   # key from .env: protected like the other secrets in .env
    try:
        return stat.S_IMODE(os.stat(_path()).st_mode) & 0o077 == 0
    except OSError:
        return False


def present() -> bool:
    try:
        _fernet()
        return True
    except KeyMissing:
        return False


def encrypt(text: str) -> bytes:
    return _fernet().encrypt(text.encode())


def decrypt(data: bytes) -> str:
    try:
        return _fernet().decrypt(bytes(data)).decode()
    except InvalidToken as e:
        raise KeyMissing("password cannot be decrypted with this key") from e


def new_value(path: str) -> None:
    """Creates a new key file with mode 600; never overwrites."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(Fernet.generate_key())


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] == "new-key":
        print(Fernet.generate_key().decode())   # for METR_SECRET_KEY in .env
    elif len(sys.argv) == 3 and sys.argv[1] == "new":
        new_value(sys.argv[2])
        print("Key created (mode 600)")
    else:
        print("Usage: python -m app.secret new-key | new <path>", file=sys.stderr)
        sys.exit(2)
