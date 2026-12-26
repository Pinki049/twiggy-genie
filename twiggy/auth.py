"""Passwords (scrypt) and opaque bearer tokens (only their hashes are stored)."""
import hashlib
import hmac
import json
import secrets
import time

from . import config, db
from .errors import CommerceError
from .guardrails import DIETS, normalise_allergens


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(actual.hex(), digest)


def _profile_values(data: dict) -> dict:
    """Validate the editable profile fields."""
    try:
        city = str(data["city"]).strip().title()
        if city == "Bangalore":
            city = "Bengaluru"
        if city not in config.CITY_CENTRES:
            raise ValueError(f"city must be one of {', '.join(config.CITY_CENTRES)}")
        diet = str(data.get("diet", "nonveg")).lower().replace("-", "")
        if diet not in DIETS:
            raise ValueError(f"diet must be one of {', '.join(DIETS)}")
        lat, lng = config.CITY_CENTRES[city]
        if data.get("lat") is not None and data.get("lng") is not None:
            lat, lng = float(data["lat"]), float(data["lng"])
        budget = int(data.get("budget") or 500)
        if not 1 <= budget <= 100_000:
            raise ValueError("budget must be between 1 and 100000")
        return {
            "diet": diet, "city": city, "lat": lat, "lng": lng, "budget": budget,
            "allergens": json.dumps(sorted(normalise_allergens(data.get("allergens", [])))),
            "address": str(data.get("address") or f"{city} city centre")[:200],
        }
    except KeyError as e:
        raise CommerceError("invalid_profile", f"missing field {e.args[0]}") from None
    except (ValueError, TypeError) as e:
        raise CommerceError("invalid_profile", str(e)) from None


def create_user(email: str, password: str, profile: dict) -> int:
    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 200:
        raise CommerceError("invalid_email", "enter a valid email address")
    if not 8 <= len(password or "") <= 200:
        raise CommerceError("weak_password", "password needs at least 8 characters")
    values = {"email": email, "password_hash": hash_password(password), **_profile_values(profile)}
    with db.connect(write=True) as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise CommerceError("email_taken", "that email is already registered", 409)
        cur = c.execute(
            "INSERT INTO users(email,password_hash,diet,allergens,city,address,lat,lng,budget) VALUES"
            "(:email,:password_hash,:diet,:allergens,:city,:address,:lat,:lng,:budget)", values)
        return cur.lastrowid


def update_profile(user_id: int, changes: dict) -> dict:
    current = get_user(user_id)
    merged = {**current, **changes}
    if "city" in changes and changes["city"] != current["city"]:
        for key in ("lat", "lng", "address"):
            if key not in changes:
                merged.pop(key)
    values = _profile_values(merged)
    with db.connect(write=True) as c:
        c.execute(
            "UPDATE users SET diet=:diet,allergens=:allergens,city=:city,address=:address,"
            "lat=:lat,lng=:lng,budget=:budget WHERE id=:id", {**values, "id": user_id})
        # A cart built for the old profile (city, diet, allergies) must not survive the change.
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM carts WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM confirmations WHERE user_id=? AND used_at IS NULL", (user_id,))
    return get_user(user_id)


def get_user(user_id: int) -> dict:
    with db.connect() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        raise CommerceError("no_user", "user not found", 404)
    user = dict(row)
    user.pop("password_hash")
    user["allergens"] = json.loads(user["allergens"])
    return user


def login(email: str, password: str) -> int:
    with db.connect() as c:
        row = c.execute("SELECT id,password_hash FROM users WHERE email=?",
                        ((email or "").strip().lower(),)).fetchone()
    if not row or not check_password(password or "", row["password_hash"]):
        raise CommerceError("bad_credentials", "wrong email or password", 401)
    return row["id"]


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(user_id: int) -> str:
    token = "twg_" + secrets.token_urlsafe(32)
    with db.connect(write=True) as c:
        c.execute("INSERT INTO tokens VALUES(?,?,?)",
                  (_digest(token), user_id, time.time() + config.TOKEN_TTL_SECONDS))
    return token


def user_for_token(token: str | None) -> int | None:
    if not token:
        return None
    with db.connect() as c:
        row = c.execute("SELECT user_id FROM tokens WHERE token_hash=? AND expires_at>?",
                        (_digest(token), time.time())).fetchone()
    return row["user_id"] if row else None


def revoke_token(token: str) -> None:
    with db.connect(write=True) as c:
        c.execute("DELETE FROM tokens WHERE token_hash=?", (_digest(token),))


def create_eval_user(profile: dict) -> str:
    """Contract for the automated tests: a fresh user with the given profile."""
    user_id = create_user(f"eval-{secrets.token_hex(8)}@twiggy.test", secrets.token_urlsafe(16), profile)
    return issue_token(user_id)
