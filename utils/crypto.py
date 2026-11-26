from cryptography.fernet import Fernet
import os
from dotenv import load_dotenv

load_dotenv()

_ENC_PREFIX = "enc:"


def _cipher() -> Fernet:
    key = os.getenv("SECRET_KEY", "").encode()
    if not key:
        raise RuntimeError("SECRET_KEY не задан в .env")
    return Fernet(key)


def encrypt_session(session_string: str) -> str:
    return _cipher().encrypt(session_string.encode()).decode()


def decrypt_session(encrypted_session: str) -> str:
    return _cipher().decrypt(encrypted_session.encode()).decode()


def encrypt_field(value: str | None) -> str | None:
    if value is None:
        return value
    return _ENC_PREFIX + _cipher().encrypt(str(value).encode()).decode()


def decrypt_field(value: str | None) -> str | None:
    """Расшифровывает поле; старые записи без префикса возвращает как есть."""
    if value and value.startswith(_ENC_PREFIX):
        return _cipher().decrypt(value[len(_ENC_PREFIX):].encode()).decode()
    return value
