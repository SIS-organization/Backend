"""Hash-ul parolelor locale (conturile USV cu e-mail și parolă).

Se folosește scrypt din biblioteca standard Python: este făcut special pentru
parole (lent și cu memorie multă, deci greu de spart prin încercări), iar fiecare
parolă are propria „sare” aleatoare. Formatul salvat în `users.password_hash`:

    scrypt$<n>$<r>$<p>$<sare base64>$<hash base64>

Parametrii sunt în text, ca să poată fi măriți mai târziu fără să invalideze
parolele existente. Conturile doar SSO au în coloană un marcaj (ex.
`!sso-fara-parola`) care nu este în acest format, deci nicio parolă nu se
potrivește cu el.
"""

import base64
import hashlib
import hmac
import secrets

PREFIX = "scrypt"
# n = 2^14, r = 8 → ~16 MB de memorie și zeci de milisecunde per verificare.
N, R, P = 2**14, 8, 1
KEY_LENGTH = 32
SALT_BYTES = 16


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """Cheia scrypt a parolei (aceiași parametri → același rezultat)."""
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=KEY_LENGTH,
        maxmem=64 * 1024 * 1024,
    )


def hash_password(password: str) -> str:
    """Hash-ul de salvat pentru o parolă nouă (cu sare aleatoare)."""
    salt = secrets.token_bytes(SALT_BYTES)
    key = _derive(password, salt, N, R, P)
    encode = base64.b64encode
    return f"{PREFIX}${N}${R}${P}${encode(salt).decode()}${encode(key).decode()}"


def is_password_hash(stored: str) -> bool:
    """Contul are o parolă locală (nu doar SSO)."""
    return stored.startswith(PREFIX + "$")


def verify_password(password: str, stored: str) -> bool:
    """Parola se potrivește cu hash-ul salvat. Comparație în timp constant.

    Un marcaj SSO sau un hash deteriorat nu se potrivește niciodată.
    """
    try:
        prefix, n, r, p, salt, key = stored.split("$")
        if prefix != PREFIX:
            return False
        expected = base64.b64decode(key, validate=True)
        actual = _derive(
            password, base64.b64decode(salt, validate=True), int(n), int(r), int(p)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# Hash fix, folosit când contul nu există sau nu are parolă: verificarea durează
# la fel de mult, deci timpul răspunsului nu arată dacă adresa are cont.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
