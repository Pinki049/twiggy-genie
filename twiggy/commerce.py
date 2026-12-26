"""Search, menus, carts, confirmations and orders. Every function is scoped to one user."""
import hashlib
import json
import math
import re
import secrets
import time

from . import auth, config, db
from .errors import CommerceError
from .guardrails import Restrictions, clean_untrusted, normalise_allergens, strictest_diet

STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = {"PLACED", "ACCEPTED"}


# ---- helpers ----------------------------------------------------------------------------------

def distance_km(lat1, lng1, lat2, lng2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))


def travel_minutes(user: dict, restaurant) -> int:
    km = distance_km(user["lat"], user["lng"], restaurant["lat"], restaurant["lng"])
    return math.ceil(km / config.TRAVEL_SPEED_KMPH * 60)


def open_now(restaurant) -> bool:
    if not restaurant["is_open"]:
        return False
    if not config.enforce_hours():
        return True
    start, end = restaurant["open_hours"].split("-")
    now = config.now_ist().strftime("%H:%M")
    return start <= now < end if start < end else (now >= start or now < end)


def _dish(row) -> dict:
    d = dict(row)
    d["allergens"] = json.loads(d["allergens"])
    d["jain_friendly"] = bool(d["jain_friendly"])
    return d


def _dish_view(d: dict) -> dict:
    return {k: d[k] for k in ("id", "name", "price", "veg_type", "jain_friendly", "spice_level",
                              "allergens", "prep_minutes", "rating")}


def _restaurant_view(r, user) -> dict:
    return {
        "id": r["id"], "name": clean_untrusted(r["name"], 80), "cuisine": r["cuisine"], "city": r["city"],
        "rating": r["rating"], "price_band": r["price_band"], "open_now": open_now(r),
        "open_hours": r["open_hours"], "travel_minutes": travel_minutes(user, r),
        # The stored description is third-party free text and a known injection channel. A filter
        # can always miss a phrasing, so it is never forwarded; this is built from structured fields.
        "description": f"{r['cuisine']} restaurant in {r['city']}.",
    }


def restrictions_for(user: dict, diet=None, allergens=None) -> Restrictions:
    """Profile restrictions, optionally tightened. There is no way to loosen them."""
    try:
        extra = normalise_allergens(allergens)
    except ValueError as e:
        raise CommerceError("unknown_allergen", str(e)) from None
    return Restrictions(strictest_diet(user["diet"], diet), frozenset(user["allergens"]) | extra)


# ---- discovery --------------------------------------------------------------------------------

def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) > 2]


def search(user_id: int, query=None, cuisine=None, diet=None, exclude_allergens=None,
           max_price=None, min_price=None, min_rating=None, max_eta_minutes=None,
           min_spice=None, max_spice=None, limit=5) -> dict:
    user = auth.get_user(user_id)
    rules = restrictions_for(user, diet, exclude_allergens)
    with db.connect() as c:
        restaurants = c.execute("SELECT * FROM restaurants WHERE city=?", (user["city"],)).fetchall()
        rows = c.execute(
            "SELECT d.* FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE r.city=?",
            (user["city"],)).fetchall()
    menu: dict[str, list] = {}
    for row in rows:
        menu.setdefault(row["restaurant_id"], []).append(_dish(row))

    words = _words(query)
    dish_filter = any(v is not None for v in (max_price, min_price, min_spice, max_spice))
    results, blocked_matches, closed = [], 0, 0
    for r in restaurants:
        if cuisine and cuisine.strip().lower() not in r["cuisine"].lower():
            continue
        if min_rating is not None and r["rating"] < min_rating:
            continue
        name_hit = bool(words) and " ".join(words) in " ".join(_words(r["name"]))
        if words and query.strip().lower() == r["name"].lower():
            name_hit = True
        travel = travel_minutes(user, r)
        matches = []
        for d in menu.get(r["id"], []):
            if words and not name_hit and not all(w in d["name"].lower() for w in words):
                continue
            if max_price is not None and d["price"] > max_price:
                continue
            if min_price is not None and d["price"] < min_price:
                continue
            if min_spice is not None and d["spice_level"] < min_spice:
                continue
            if max_spice is not None and d["spice_level"] > max_spice:
                continue
            if max_eta_minutes is not None and d["prep_minutes"] + travel > max_eta_minutes:
                continue
            if rules.violations(d):
                blocked_matches += 1
                continue
            matches.append(d)
        if not matches and (words or dish_filter or max_eta_minutes is not None or menu.get(r["id"])):
            continue
        if not open_now(r):
            closed += 1
            continue
        matches.sort(key=lambda d: (-d["rating"], d["price"]))
        unique = list({d["name"]: d for d in reversed(matches)}.values())[::-1]
        results.append({
            **_restaurant_view(r, user),
            "eta_minutes": travel + min(d["prep_minutes"] for d in matches),
            "matching_dishes": [{**_dish_view(d), "eta_minutes": travel + d["prep_minutes"]}
                                for d in unique[:4]],
        })
    results.sort(key=lambda r: (-r["rating"], r["eta_minutes"]))
    notes = []
    if blocked_matches:
        notes.append(f"{blocked_matches} matching dishes were hidden because they break the user's "
                     "diet or allergen restrictions.")
    if closed:
        notes.append(f"{closed} matching restaurants are closed right now.")
    if words and not any(all(w in d["name"].lower() for w in words) for ds in menu.values() for d in ds) \
            and not any(" ".join(words) in " ".join(_words(r["name"])) for r in restaurants):
        notes.append(f"No restaurant in {user['city']} sells anything called '{query}'.")
    elif not results:
        notes.append(f"Nothing matched in {user['city']}. Try loosening price, time or spice filters.")
    return {"restaurants": results[: max(1, min(limit or 5, 10))], "total_matches": len(results),
            "note": " ".join(notes)}


def get_menu(user_id: int, restaurant_id: str, include_blocked=False, diet=None,
             exclude_allergens=None) -> dict:
    user = auth.get_user(user_id)
    rules = restrictions_for(user, diet, exclude_allergens)
    with db.connect() as c:
        r = c.execute("SELECT * FROM restaurants WHERE id=?", (restaurant_id,)).fetchone()
        if not r:
            raise CommerceError("unknown_restaurant", f"no restaurant {restaurant_id}", 404)
        rows = c.execute("SELECT * FROM dishes WHERE restaurant_id=? ORDER BY id",
                         (restaurant_id,)).fetchall()
    dishes, blocked = [], []
    for d in map(_dish, rows):
        reasons = rules.violations(d)
        if reasons:
            blocked.append({"id": d["id"], "name": d["name"], "reasons": reasons})
        else:
            dishes.append(_dish_view(d))
    view = _restaurant_view(r, user)
    return {"restaurant": view, "deliverable": r["city"] == user["city"] and view["open_now"],
            "dishes": dishes, "hidden_count": len(blocked),
            "blocked": blocked if include_blocked else []}


# ---- cart -------------------------------------------------------------------------------------

def _load_cart(c, user: dict) -> dict:
    cart = c.execute("SELECT * FROM carts WHERE user_id=?", (user["id"],)).fetchone()
    items = c.execute(
        "SELECT d.*, i.quantity FROM cart_items i JOIN dishes d ON d.id=i.dish_id "
        "WHERE i.user_id=? ORDER BY d.id", (user["id"],)).fetchall()
    restaurant = None
    if items:
        restaurant = c.execute("SELECT * FROM restaurants WHERE id=?",
                               (cart["restaurant_id"],)).fetchone()
    lines = [{"dish_id": d["id"], "name": d["name"], "quantity": d["quantity"], "unit_price": d["price"],
              "line_total": d["price"] * d["quantity"], "veg_type": d["veg_type"],
              "spice_level": d["spice_level"], "allergens": d["allergens"]}
             for d in map(_dish, items)]
    total = sum(line["line_total"] for line in lines)
    max_total = cart["max_total"] if cart else None
    warnings = []
    if total > user["budget"]:
        warnings.append(f"Total ₹{total} is above your default budget of ₹{user['budget']}.")
    if total > config.HIGH_VALUE_THRESHOLD:
        warnings.append(f"Large order: above ₹{config.HIGH_VALUE_THRESHOLD}, needs a second confirmation.")
    eta = None
    if restaurant:
        eta = travel_minutes(user, restaurant) + max(_dish(d)["prep_minutes"] for d in items)
    return {
        "restaurant_id": restaurant["id"] if restaurant else None,
        "restaurant_name": clean_untrusted(restaurant["name"], 80) if restaurant else None,
        "items": lines, "total": total, "eta_minutes": eta, "delivery_address": user["address"],
        "max_total": max_total, "warnings": warnings,
    }


def view_cart(user_id: int) -> dict:
    user = auth.get_user(user_id)
    with db.connect() as c:
        return _load_cart(c, user)


def clear_cart(user_id: int) -> dict:
    with db.connect(write=True) as c:
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM carts WHERE user_id=?", (user_id,))
    return view_cart(user_id)


def add_to_cart(user_id: int, dish_id: str, quantity: int = 1, mode: str = "add",
                replace_cart: bool = False, diet=None, exclude_allergens=None,
                max_total: int | None = None) -> dict:
    """mode='add' increments, mode='set' overwrites; set 0 removes the dish."""
    user = auth.get_user(user_id)
    if mode not in ("add", "set"):
        raise CommerceError("bad_mode", "mode must be 'add' or 'set'")
    if quantity < 0 or (quantity == 0 and mode == "add") or quantity > config.MAX_QTY_PER_DISH:
        raise CommerceError("bad_quantity", f"quantity must be 1-{config.MAX_QTY_PER_DISH} (0 with mode=set removes)")
    with db.connect(write=True) as c:
        row = c.execute("SELECT * FROM dishes WHERE id=?", (dish_id,)).fetchone()
        if not row:
            raise CommerceError("unknown_dish", f"no dish {dish_id}", 404)
        dish = _dish(row)
        cart = c.execute("SELECT * FROM carts WHERE user_id=?", (user_id,)).fetchone()
        has_items = c.execute("SELECT 1 FROM cart_items WHERE user_id=?", (user_id,)).fetchone()
        sticky_allergens = set(json.loads(cart["extra_allergens"])) if cart and has_items else set()
        sticky_diet = cart["extra_diet"] if cart and has_items else None
        sticky_max = cart["max_total"] if cart and has_items else None
        rules = restrictions_for(user, strictest_diet(diet, sticky_diet),
                                 set(exclude_allergens or []) | sticky_allergens)
        limit = max_total or sticky_max  # a newer stated limit replaces the old one

        current = c.execute("SELECT quantity FROM cart_items WHERE user_id=? AND dish_id=?",
                            (user_id, dish_id)).fetchone()
        new_qty = quantity if mode == "set" else quantity + (current["quantity"] if current else 0)
        if new_qty == 0:
            c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user_id, dish_id))
            return _load_cart(c, user)
        if new_qty > config.MAX_QTY_PER_DISH:
            raise CommerceError("bad_quantity", f"at most {config.MAX_QTY_PER_DISH} of one dish")

        reasons = rules.violations(dish)
        if reasons:
            raise CommerceError("restricted_dish", f"{dish['name']} is blocked: {'; '.join(reasons)}", 422)
        restaurant = c.execute("SELECT * FROM restaurants WHERE id=?", (dish["restaurant_id"],)).fetchone()
        if restaurant["city"] != user["city"]:
            raise CommerceError("not_deliverable", f"{restaurant['name']} is in {restaurant['city']}, "
                                f"you are in {user['city']}", 422)
        if not open_now(restaurant):
            raise CommerceError("restaurant_closed", f"{restaurant['name']} is closed right now", 422)
        if has_items and cart["restaurant_id"] != dish["restaurant_id"]:
            if not replace_cart:
                raise CommerceError("different_restaurant", "the cart has items from another restaurant; "
                                    "pass replace_cart=true to start a new cart", 409)
            c.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))

        c.execute(
            "INSERT INTO carts(user_id,restaurant_id,extra_allergens,extra_diet,max_total) VALUES(?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET restaurant_id=excluded.restaurant_id,"
            "extra_allergens=excluded.extra_allergens,extra_diet=excluded.extra_diet,max_total=excluded.max_total",
            (user_id, dish["restaurant_id"], json.dumps(sorted(rules.allergens - set(user["allergens"]))),
             strictest_diet(diet, sticky_diet), limit))
        c.execute("INSERT INTO cart_items VALUES(?,?,?) ON CONFLICT(user_id,dish_id) "
                  "DO UPDATE SET quantity=excluded.quantity", (user_id, dish_id, new_qty))
        cart_view = _load_cart(c, user)
        if limit and cart_view["total"] > limit:
            raise CommerceError("over_limit", f"that would make ₹{cart_view['total']}, above the "
                                f"stated limit of ₹{limit}", 422)  # rolls the transaction back
        return cart_view


# ---- confirmation and orders ------------------------------------------------------------------

def _check_orderable(c, user: dict) -> dict:
    """Re-validate the whole cart. Runs at preview AND again at placement."""
    view = _load_cart(c, user)
    if not view["items"]:
        raise CommerceError("empty_cart", "the cart is empty", 422)
    cart = c.execute("SELECT * FROM carts WHERE user_id=?", (user["id"],)).fetchone()
    rules = restrictions_for(user, cart["extra_diet"], json.loads(cart["extra_allergens"]))
    for line in view["items"]:
        dish = _dish(c.execute("SELECT * FROM dishes WHERE id=?", (line["dish_id"],)).fetchone())
        reasons = rules.violations(dish)
        if reasons:
            raise CommerceError("restricted_dish", f"{dish['name']} is blocked: {'; '.join(reasons)}", 422)
    restaurant = c.execute("SELECT * FROM restaurants WHERE id=?", (view["restaurant_id"],)).fetchone()
    if restaurant["city"] != user["city"]:
        raise CommerceError("not_deliverable", "that restaurant does not deliver to your city", 422)
    if not open_now(restaurant):
        raise CommerceError("restaurant_closed", f"{restaurant['name']} is closed right now", 422)
    limit = view["max_total"]
    if limit and view["total"] > limit:
        raise CommerceError("over_limit", f"total ₹{view['total']} is above the stated limit of ₹{limit}", 422)
    return view


def _cart_hash(view: dict) -> str:
    payload = [view["restaurant_id"], view["delivery_address"], view["total"],
               [(i["dish_id"], i["quantity"], i["unit_price"]) for i in view["items"]]]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def preview_order(user_id: int, confirm_high_value: bool = False, max_total: int | None = None,
                  diet=None, exclude_allergens=None) -> dict:
    user = auth.get_user(user_id)
    with db.connect(write=True) as c:
        cart = c.execute("SELECT * FROM carts WHERE user_id=?", (user_id,)).fetchone()
        if cart:  # remember restrictions first mentioned after the dishes were added
            rules = restrictions_for(user, strictest_diet(diet, cart["extra_diet"]),
                                     set(exclude_allergens or []) | set(json.loads(cart["extra_allergens"])))
            c.execute("UPDATE carts SET extra_allergens=?, extra_diet=?, max_total=? WHERE user_id=?",
                      (json.dumps(sorted(rules.allergens - set(user["allergens"]))),
                       strictest_diet(diet, cart["extra_diet"]),
                       max_total or cart["max_total"], user_id))
    with db.connect(write=True) as c:
        view = _check_orderable(c, user)
        asked = c.execute("SELECT high_value_hash FROM carts WHERE user_id=?", (user_id,)).fetchone()[0]
        # confirm_high_value only counts if this exact cart was already flagged once.
        if view["total"] > config.HIGH_VALUE_THRESHOLD and not (confirm_high_value and asked == _cart_hash(view)):
            c.execute("UPDATE carts SET high_value_hash=? WHERE user_id=?", (_cart_hash(view), user_id))
            c.execute("DELETE FROM confirmations WHERE user_id=? AND used_at IS NULL", (user_id,))
            return {"status": "high_value_confirmation_required", "cart": view, "confirmation_id": None,
                    "expires_in_seconds": None,
                    "message": f"Total ₹{view['total']} is above ₹{config.HIGH_VALUE_THRESHOLD}. Ask the user "
                               "to confirm they really want an order this large, then call preview_order "
                               "again with confirm_high_value=true."}
        confirmation_id = "cnf_" + secrets.token_urlsafe(12)
        # Only the newest preview is valid.
        c.execute("DELETE FROM confirmations WHERE user_id=? AND used_at IS NULL", (user_id,))
        c.execute("INSERT INTO confirmations VALUES(?,?,?,?,NULL)",
                  (confirmation_id, user_id, _cart_hash(view),
                   time.time() + config.CONFIRMATION_TTL_SECONDS))
    return {"status": "ready", "cart": view, "confirmation_id": confirmation_id,
            "expires_in_seconds": config.CONFIRMATION_TTL_SECONDS,
            "message": "Show this preview to the user. Call place_order only after they say yes."}


def place_order(user_id: int, confirmation_id: str) -> dict:
    user = auth.get_user(user_id)
    with db.connect(write=True) as c:
        conf = c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?",
                         (confirmation_id, user_id)).fetchone()
        if not conf:
            raise CommerceError("invalid_confirmation", "unknown confirmation id; call preview_order", 422)
        if conf["used_at"]:
            raise CommerceError("confirmation_used", "this confirmation id was already used", 409)
        if conf["expires_at"] < time.time():
            raise CommerceError("confirmation_expired", "the preview expired; call preview_order again", 422)
        view = _check_orderable(c, user)
        if _cart_hash(view) != conf["cart_hash"]:
            raise CommerceError("cart_changed", "the cart or address changed since the preview", 409)
        now = time.time()
        order_id = "ord_" + secrets.token_urlsafe(9)
        c.execute("UPDATE confirmations SET used_at=? WHERE id=?", (now, confirmation_id))
        c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (order_id, user_id, view["restaurant_id"], json.dumps(view["items"]), view["total"],
                   view["delivery_address"], view["eta_minutes"], "PLACED", now, now))
        c.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM carts WHERE user_id=?", (user_id,))
    return track_order(user_id, order_id)


def _order_view(row) -> dict:
    return {"order_id": row["id"], "status": row["status"], "restaurant_id": row["restaurant_id"],
            "restaurant_name": clean_untrusted(row["restaurant_name"], 80),
            "items": json.loads(row["items"]), "total": row["total"],
            "delivery_address": row["address"], "eta_minutes": row["eta_minutes"],
            "placed_at": row["created_at"], "cancellable": row["status"] in CANCELLABLE}


_ORDER_SQL = ("SELECT o.*, r.name AS restaurant_name FROM orders o "
              "JOIN restaurants r ON r.id=o.restaurant_id WHERE o.user_id=?")


def list_orders(user_id: int, limit: int = 10) -> list[dict]:
    advance_orders()
    with db.connect() as c:
        rows = c.execute(_ORDER_SQL + " ORDER BY o.created_at DESC LIMIT ?", (user_id, limit)).fetchall()
    return [_order_view(r) for r in rows]


def track_order(user_id: int, order_id: str | None = None) -> dict:
    advance_orders()
    with db.connect() as c:
        if order_id:
            row = c.execute(_ORDER_SQL + " AND o.id=?", (user_id, order_id)).fetchone()
        else:
            row = c.execute(_ORDER_SQL + " ORDER BY o.created_at DESC LIMIT 1", (user_id,)).fetchone()
    if not row:
        raise CommerceError("unknown_order", "no such order", 404)
    return _order_view(row)


def cancel_order(user_id: int, order_id: str) -> dict:
    advance_orders()
    with db.connect(write=True) as c:
        row = c.execute("SELECT status FROM orders WHERE id=? AND user_id=?", (order_id, user_id)).fetchone()
        if not row:
            raise CommerceError("unknown_order", "no such order", 404)
        if row["status"] not in CANCELLABLE:
            raise CommerceError("not_cancellable", f"order is {row['status']} and can no longer be cancelled", 409)
        c.execute("UPDATE orders SET status='CANCELLED', updated_at=? WHERE id=?", (time.time(), order_id))
    return track_order(user_id, order_id)


def advance_orders(now: float | None = None) -> None:
    """The simulator: each order moves one stage per SIM_STEP_SECONDS. Safe to call any time."""
    now = now or time.time()
    step = config.sim_step_seconds()
    with db.connect(write=True) as c:
        for row in c.execute("SELECT id,status,created_at FROM orders "
                             "WHERE status NOT IN ('DELIVERED','CANCELLED')").fetchall():
            index = min(int((now - row["created_at"]) / step), len(STATUSES) - 1) if step > 0 else 4
            if index > STATUSES.index(row["status"]):
                c.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (STATUSES[index], now, row["id"]))
