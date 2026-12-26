"""Group orders: friends add to the host's cart from a shared link. Only the host can order.

Food is shared, so every dish must be safe for the host and for everyone who has added something.
That reuses the cart's sticky restrictions, and any addition voids an earlier preview.
"""
import secrets
import time

from . import auth, commerce, db
from .errors import CommerceError
from .guardrails import clean_untrusted

LINK_TTL_SECONDS = 3600
MAX_PER_ADD = 5


def create_link(host_id: int) -> str:
    cart = commerce.view_cart(host_id)
    if not cart["restaurant_id"]:
        raise CommerceError("empty_cart", "add one dish first, so friends know which restaurant", 422)
    token = secrets.token_urlsafe(16)
    with db.connect(write=True) as c:
        c.execute("DELETE FROM group_links WHERE host_id=?", (host_id,))
        c.execute("INSERT INTO group_links VALUES(?,?,?,?)",
                  (token, host_id, cart["restaurant_id"], time.time() + LINK_TTL_SECONDS))
    return token


def _resolve(token: str) -> tuple[int, str, dict]:
    with db.connect() as c:
        row = c.execute("SELECT * FROM group_links WHERE token=? AND expires_at>?",
                        (token, time.time())).fetchone()
    if row:
        cart = commerce.view_cart(row["host_id"])
        if cart["restaurant_id"] == row["restaurant_id"]:
            return row["host_id"], row["restaurant_id"], cart
    raise CommerceError("link_closed", "this group order is closed or expired", 404)


def view(token: str, diet: str | None = None, allergens: list[str] | None = None) -> dict:
    """What a friend sees: no address, email or other profile data of the host."""
    host_id, restaurant_id, cart = _resolve(token)
    menu = commerce.get_menu(host_id, restaurant_id, diet=diet, exclude_allergens=allergens)
    return {"restaurant_name": menu["restaurant"]["name"], "dishes": menu["dishes"],
            "items": [{"name": i["name"], "quantity": i["quantity"]} for i in cart["items"]],
            "total": cart["total"]}


def add(token: str, name: str, dish_id: str, quantity: int = 1,
        diet: str | None = None, allergens: list[str] | None = None) -> dict:
    host_id, restaurant_id, _ = _resolve(token)
    name = clean_untrusted(str(name).strip(), 30)
    if not name:
        raise CommerceError("name_required", "enter your name")
    if not 1 <= quantity <= MAX_PER_ADD:
        raise CommerceError("bad_quantity", f"add 1 to {MAX_PER_ADD} at a time")
    with db.connect() as c:
        dish = c.execute("SELECT name FROM dishes WHERE id=? AND restaurant_id=?",
                         (dish_id, restaurant_id)).fetchone()
    if not dish:
        raise CommerceError("unknown_dish", "that dish is not on this restaurant's menu", 404)
    # Check this friend's restrictions against what is already in the shared cart.
    rules = commerce.restrictions_for(auth.get_user(host_id), diet, allergens)
    safe = {d["id"] for d in commerce.get_menu(host_id, restaurant_id, diet=diet,
                                               exclude_allergens=allergens)["dishes"]}
    unsafe = [i["name"] for i in commerce.view_cart(host_id)["items"] if i["dish_id"] not in safe]
    if unsafe:
        raise CommerceError("unsafe_for_you", f"the shared cart has food you can't eat ({', '.join(unsafe)}). "
                            "Ask the host to remove it first.", 422)
    commerce.add_to_cart(host_id, dish_id, quantity, diet=rules.diet, exclude_allergens=sorted(rules.allergens))
    with db.connect(write=True) as c:
        c.execute("INSERT INTO group_additions VALUES(?,?,?,?)", (token, name, dish["name"], quantity))
    return view(token, diet, allergens)


def additions(host_id: int) -> list[dict]:
    with db.connect() as c:
        rows = c.execute(
            "SELECT a.name, a.dish_name, a.quantity FROM group_additions a JOIN group_links l ON l.token=a.token "
            "WHERE l.host_id=? AND l.expires_at>? ORDER BY a.rowid", (host_id, time.time())).fetchall()
    return [dict(r) for r in rows]
