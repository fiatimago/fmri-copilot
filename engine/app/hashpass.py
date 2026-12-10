"""Genera la línea FMRI_USERS de engine/.env:  python -m app.hashpass"""
from __future__ import annotations

import getpass
import sys

from .auth import MAX_PASSWORD, USER_RX, hash_password

MIN_PASSWORD = 10


def main() -> None:
    user = input("Usuario: ").strip()
    if not USER_RX.match(user):
        sys.exit("El usuario solo puede llevar letras, números, - y _")
    password = getpass.getpass("Clave (no se ve al escribir): ")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        sys.exit(f"La clave debe tener entre {MIN_PASSWORD} y {MAX_PASSWORD} caracteres")
    if getpass.getpass("Repite la clave: ") != password:
        sys.exit("Las claves no coinciden")
    print("\nPega esta línea en engine/.env (si ya hay usuarios, sepáralos con coma en la misma línea):\n")
    print(f"FMRI_USERS={user}:{hash_password(password)}")


if __name__ == "__main__":
    main()
