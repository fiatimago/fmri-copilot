"""Inicio de sesión del modo servidor: usuarios con la clave en hash, sesiones en memoria y freno de intentos.

Las sesiones viven en memoria: al reiniciar el motor hay que volver a entrar.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from http.cookies import CookieError, SimpleCookie

ITERATIONS = 600_000
COOKIE = "fmri_sesion"
# Marca legible por la página (no es secreta): dice que la sirvió el motor de ese host (docs/js/nav.js).
MARK = "fmri_servidor"
MAX_FAILS = 5          # intentos fallidos desde una misma IP…
BLOCK_S = 300          # …antes de esperar este tiempo
MAX_USER = 64
MAX_PASSWORD = 256
USER_RX = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
HASH_RX = re.compile(r"^pbkdf2_sha256\.(\d{1,8})\.([0-9a-f]{32})\.([0-9a-f]{64})$")

# Páginas y archivos que se ven sin sesión: solo lo que necesita la página de inicio de sesión.
PUBLIC = {"/login", "/login.html", "/css/style.css", "/assets/logo-128.png", "/assets/favicon-64.png"}
PUBLIC_PREFIX = "/vendor/fonts/"


class AuthError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def hash_password(password: str, salt: str | None = None, iterations: int = ITERATIONS) -> str:
    """Con puntos y no con $: start.sh lee .env con bash, que expandiría los $."""
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations)
    return f"pbkdf2_sha256.{iterations}.{salt}.{dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    m = HASH_RX.match(stored)
    return bool(m) and hmac.compare_digest(hash_password(password, m[2], int(m[1])), stored)


def parse_users(raw: str) -> dict[str, str]:
    users = {}
    for item in filter(None, (x.strip() for x in raw.split(","))):
        name, _, h = item.partition(":")
        m = HASH_RX.match(h)
        if not USER_RX.match(name) or not m or int(m[1]) < 1:
            raise ValueError("FMRI_USERS tiene un usuario mal escrito. Genera la línea con: python -m app.hashpass")
        users[name] = h
    if not users:
        raise ValueError("el modo servidor necesita FMRI_USERS. Genera la línea con: python -m app.hashpass")
    return users


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, users: dict[str, str], hours: float = 12.0, secure: bool = False):
        self.users = users
        self.seconds = int(hours * 3600)
        self.secure = secure
        self._lock = threading.Lock()
        self._checking = threading.Lock()                  # una clave a la vez: el hash ocupa un núcleo
        self._sessions: dict[str, tuple[str, float]] = {}  # hash del token → (usuario, vence)
        self._fails: dict[str, list[float]] = {}           # IP → horas de los intentos fallidos
        self._dummy = hash_password("x", "0" * 32)

    @classmethod
    def from_settings(cls, s) -> "Auth":
        return cls(parse_users(s.users), s.session_hours, s.cookie_secure)

    # ---- entrar y salir
    def login(self, ip: str, user: str, password: str) -> str:
        with self._checking:
            now = time.time()
            with self._lock:
                self._fails = {k: f for k, v in self._fails.items() if (f := [t for t in v if now - t < BLOCK_S])}
                if len(self._fails.get(ip, [])) >= MAX_FAILS:
                    raise AuthError(429, "Demasiados intentos. Espera 5 minutos.")
            long = len(user) > MAX_USER or len(password) > MAX_PASSWORD
            # Con un usuario que no existe se calcula igual: el tiempo de respuesta no delata cuáles existen.
            good = not long and check_password(password, self.users.get(user, self._dummy)) and user in self.users
            with self._lock:
                if not good:
                    self._fails.setdefault(ip, []).append(now)
                    raise AuthError(401, "Usuario o clave incorrectos")
                self._fails.pop(ip, None)
                self._sessions = {k: v for k, v in self._sessions.items() if v[1] > now}
                token = secrets.token_urlsafe(32)
                self._sessions[_digest(token)] = (user, now + self.seconds)
                return token

    def user(self, cookie: str | None) -> str | None:
        token = _token(cookie)
        with self._lock:
            name, until = self._sessions.get(_digest(token), (None, 0)) if token else (None, 0)
        return name if until > time.time() else None

    def logout(self, cookie: str | None) -> None:
        token = _token(cookie)
        with self._lock:
            self._sessions.pop(_digest(token) if token else "", None)

    def cookies(self, token: str | None, host: str = "") -> list[str]:
        """Cabeceras Set-Cookie al entrar (o para borrarlas, con token=None)."""
        age = self.seconds if token else 0
        tail = f"; Path=/; Max-Age={age}; SameSite=Strict" + ("; Secure" if self.secure else "")
        return [f"{COOKIE}={token or ''}{tail}; HttpOnly", f"{MARK}={host if token else ''}{tail}"]

    @staticmethod
    def public(path: str) -> bool:
        return path in PUBLIC or path.startswith(PUBLIC_PREFIX)


def _token(cookie: str | None) -> str | None:
    try:
        c = SimpleCookie(cookie or "").get(COOKIE)
    except CookieError:
        return None
    return c.value if c and c.value else None
