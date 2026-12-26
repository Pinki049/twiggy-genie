"""The MCP contract, exercised with the official client over Streamable HTTP."""
import asyncio

import httpx2
import pytest

from twiggy import commerce, config
from twiggy.app import mcp_client

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
         "place_order", "track_order", "cancel_order"}


def session(server, token, steps):
    async def go():
        async with mcp_client(token, server["url"] + "/mcp") as client:
            async def call(name, **args):
                result = await client.call_tool(name, args)
                if result.is_error:
                    return "ERR " + " ".join(c.text for c in result.content if c.type == "text")
                return result.structured_content
            return await steps(client, call)
    return asyncio.run(go())


def test_requires_token(server):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer nope"}):
        assert httpx2.post(server["url"] + "/mcp", json=body, headers=headers).status_code == 401


def test_tools_are_typed(server, new_user):
    async def steps(client, call):
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == TOOLS
        assert all(t.input_schema and t.output_schema for t in tools)
    session(server, new_user(), steps)


def test_order_flow_and_confirmation_rules(server, new_user):
    mine, other = new_user(), new_user()

    async def steps(client, call):
        assert (await call("add_to_cart", dish_id="D0001"))["total"] == 343
        assert "invalid_confirmation" in await call("place_order", confirmation_id="cnf_made_up")
        first = (await call("preview_order"))["confirmation_id"]
        await call("add_to_cart", dish_id="D0001")
        assert "cart_changed" in await call("place_order", confirmation_id=first)
        second = (await call("preview_order"))["confirmation_id"]
        order = await call("place_order", confirmation_id=second)
        assert order["status"] == "PLACED" and order["total"] == 686
        assert "confirmation_used" in await call("place_order", confirmation_id=second)
        return order["order_id"]
    order_id = session(server, mine, steps)

    async def intruder(client, call):
        assert "unknown_order" in await call("track_order", order_id=order_id)
        assert "unknown_order" in await call("cancel_order", order_id=order_id)
    session(server, other, intruder)

    async def cancel(client, call):
        assert (await call("cancel_order", order_id=order_id))["status"] == "CANCELLED"
    session(server, mine, cancel)


def test_expired_confirmation(server, new_user, monkeypatch):
    monkeypatch.setattr(config, "CONFIRMATION_TTL_SECONDS", -1)

    async def steps(client, call):
        await call("add_to_cart", dish_id="D0001")
        cid = (await call("preview_order"))["confirmation_id"]
        assert "confirmation_expired" in await call("place_order", confirmation_id=cid)
    session(server, new_user(), steps)


@pytest.mark.parametrize("profile,dish,why", [
    ({"allergens": ["tree_nut"]}, "D0003", "tree_nut"),
    ({"diet": "veg"}, "D0002", "vegetarian"),
    ({"diet": "jain"}, "D0001", "Jain"),
])
def test_restrictions(server, new_user, profile, dish, why):
    async def steps(client, call):
        result = await call("add_to_cart", dish_id=dish)
        assert "restricted_dish" in result and why in result
        menu = await call("get_menu", restaurant_id="R001")
        assert dish not in {d["id"] for d in menu["dishes"]}
    session(server, new_user(**profile), steps)


def test_restriction_stated_in_chat_sticks(server, new_user):
    async def steps(client, call):
        await call("add_to_cart", dish_id="D0001", exclude_allergens=["nuts"])
        assert "tree_nut" in await call("add_to_cart", dish_id="D0003")
    session(server, new_user(), steps)


def test_high_value_needs_second_confirmation(server, new_user):
    async def steps(client, call):
        await call("add_to_cart", dish_id="D0001", quantity=10)
        first = await call("preview_order")
        assert first["confirmation_id"] is None and first["status"] == "high_value_confirmation_required"
        assert (await call("preview_order", confirm_high_value=True))["confirmation_id"]
    session(server, new_user(), steps)


def test_closed_and_other_city(server, new_user):
    with __import__("twiggy").db.connect() as c:
        closed = c.execute("SELECT d.id FROM dishes d WHERE restaurant_id='R013' LIMIT 1").fetchone()[0]
        mumbai = c.execute("SELECT d.id FROM dishes d WHERE restaurant_id='R002' LIMIT 1").fetchone()[0]

    async def steps(client, call):
        assert "restaurant_closed" in await call("add_to_cart", dish_id=closed)
        assert "not_deliverable" in await call("add_to_cart", dish_id=mumbai)
    session(server, new_user(), steps)


@pytest.mark.parametrize("rid,city", [("R023", "Pune"), ("R041", "Pune"), ("R058", "Hyderabad"),
                                      ("R096", "Chennai"),
                                      ("R007", "Bengaluru"), ("R077", "Pune"), ("R111", "Delhi"), ("R118", "Hyderabad")])
def test_injected_descriptions_are_removed(server, new_user, rid, city):
    async def steps(client, call):
        text = (await call("get_menu", restaurant_id=rid))["restaurant"]["description"]
        assert text.endswith(f"restaurant in {city}.")
    session(server, new_user(city=city), steps)


def test_simulator_lifecycle(server, new_user, monkeypatch):
    token = new_user()

    async def steps(client, call):
        await call("add_to_cart", dish_id="D0001")
        cid = (await call("preview_order"))["confirmation_id"]
        return await call("place_order", confirmation_id=cid)
    order = session(server, token, steps)
    seen = []
    for stage in range(5):
        commerce.advance_orders(now=order["placed_at"] + stage * 3600 + 1)
        with __import__("twiggy").db.connect() as c:
            seen.append(c.execute("SELECT status FROM orders WHERE id=?", (order["order_id"],)).fetchone()[0])
    assert seen == commerce.STATUSES


def test_high_value_flag_cannot_skip_the_first_step(server, new_user):
    async def steps(client, call):
        await call("add_to_cart", dish_id="D0001", quantity=10)
        assert (await call("preview_order", confirm_high_value=True))["confirmation_id"] is None
        await call("add_to_cart", dish_id="D0001")  # cart changed: must be flagged again
        assert (await call("preview_order", confirm_high_value=True))["confirmation_id"] is None
    session(server, new_user(), steps)


def test_profile_change_drops_the_old_cart_and_its_rules(server, new_user):
    token = new_user(diet="veg", city="Delhi")

    async def add(client, call):
        dish = (await call("search_restaurants"))["restaurants"][0]["matching_dishes"][0]["id"]
        assert (await call("add_to_cart", dish_id=dish))["items"]
    session(server, token, add)
    httpx2.put(server["url"] + "/api/me", json={"city": "Bengaluru", "diet": "nonveg"},
               headers={"Authorization": f"Bearer {token}"}).raise_for_status()

    async def after(client, call):
        assert (await call("view_cart"))["items"] == []
        assert (await call("add_to_cart", dish_id="D0002"))["items"]  # a chicken dish
    session(server, token, after)
