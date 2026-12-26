"""Group orders: friends can add food, never order, and never make the cart unsafe."""
import httpx2


def setup(server, token, dish="D0001"):
    auth = {"Authorization": f"Bearer {token}"}
    url = server["url"]
    httpx2.post(url + "/api/cart", json={"dish_id": dish}, headers=auth).raise_for_status()
    link = httpx2.post(url + "/api/group", json={}, headers=auth).json()["token"]
    return auth, f"{url}/api/group/{link}"


def test_friend_adds_and_old_preview_is_void(server, new_user):
    auth, join = setup(server, new_user())
    cid = httpx2.post(server["url"] + "/api/orders/preview", json={}, headers=auth).json()["confirmation_id"]
    reply = httpx2.post(join, json={"name": "Asha", "dish_id": "D0005"})
    assert reply.status_code == 200 and len(reply.json()["items"]) == 2
    assert "delivery_address" not in reply.text
    stale = httpx2.post(server["url"] + "/api/orders", json={"confirmation_id": cid}, headers=auth)
    assert stale.json()["error"] == "cart_changed"
    assert httpx2.get(server["url"] + "/api/group", headers=auth).json()[0]["name"] == "Asha"


def test_friend_restrictions_protect_the_shared_cart(server, new_user):
    _, join = setup(server, new_user(), dish="D0002")  # chicken is already in the cart
    reply = httpx2.post(join, json={"name": "Ravi", "dish_id": "D0005", "diet": "veg"})
    assert reply.json()["error"] == "unsafe_for_you"


def test_host_restrictions_apply_to_friends(server, new_user):
    _, join = setup(server, new_user(allergens=["tree_nut"]))
    assert httpx2.post(join, json={"name": "A", "dish_id": "D0003"}).json()["error"] == "restricted_dish"


def test_link_dies_with_the_cart(server, new_user):
    auth, join = setup(server, new_user())
    httpx2.delete(server["url"] + "/api/cart", headers=auth)
    assert httpx2.get(join).status_code == 404
