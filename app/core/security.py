"""Password hashing for `business.driver.password_hash`."""

import bcrypt

# bcrypt ignores anything past 72 bytes, which would silently weaken a long password.
_MAX_PASSWORD_BYTES = 72
_SALT_ROUNDS = 12


def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > _MAX_PASSWORD_BYTES:
        raise ValueError("password exceeds the bcrypt input limit")
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=_SALT_ROUNDS)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        # Not a valid bcrypt hash (truncated column, foreign hash format, empty).
        return False
