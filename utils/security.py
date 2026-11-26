"""Подписанные токены и ограничение частоты запросов (без внешних зависимостей)."""
import os
import threading
import time

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

REGISTRATION_SALT = "registration"
DELETE_SALT = "delete"

REGISTRATION_TOKEN_MAX_AGE = 24 * 60 * 60


def _serializer() -> URLSafeTimedSerializer:
    secret = os.getenv("SECRET_KEY", "")
    if not secret:
        raise RuntimeError("SECRET_KEY не задан в .env")
    return URLSafeTimedSerializer(secret, salt="stopextremism")


def create_user_token(user_id: int, salt: str) -> str:
    return _serializer().dumps({"uid": int(user_id)}, salt=salt)


def read_user_token(token: str, salt: str, max_age: int = REGISTRATION_TOKEN_MAX_AGE) -> int | None:
    if not token:
        return None
    try:
        data = _serializer().loads(token, salt=salt, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    uid = data.get("uid")
    return uid if isinstance(uid, int) else None


class RateLimiter:
    """Скользящее окно в памяти процесса."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._events: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if not key:
            return False
        now = time.monotonic()
        with self._lock:
            stamps = [t for t in self._events.get(key, []) if now - t < self.window]
            if len(stamps) >= self.limit:
                self._events[key] = stamps
                return False
            stamps.append(now)
            self._events[key] = stamps
            # ponytail: грубая чистка, чтобы словарь не рос бесконечно
            if len(self._events) > 5000:
                self._events = {
                    k: [t for t in v if now - t < self.window]
                    for k, v in self._events.items()
                }
                self._events = {k: v for k, v in self._events.items() if v}
            return True
