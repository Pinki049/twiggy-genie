"""One ASGI app: REST commerce API, MCP endpoint at /mcp, Genie chat and the web page."""
import asyncio
import contextlib
import json
import logging
import os
import time
from collections import defaultdict, deque

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import httpx2

from genie.agent import Genie, Session
from genie.llm import LLM, LLMError

from . import auth, commerce, config, db, group
from .errors import CommerceError
from .mcp_server import build_mcp

log = logging.getLogger("twiggy")
COOKIE = "twiggy_session"
_attempts: dict[str, deque] = defaultdict(deque)
_sessions: dict[int, Session] = {}
_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


def _token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE)


def _user(request: Request) -> int:
    user_id = auth.user_for_token(_token(request))
    if user_id is None:
        raise CommerceError("unauthorized", "log in first", 401)
    return user_id


async def _body(request: Request) -> dict:
    # Requiring a JSON content type also stops cross-site form posts.
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise CommerceError("bad_request", "send application/json", 415)
    try:
        data = await request.json()
    except ValueError:
        raise CommerceError("bad_request", "invalid JSON") from None
    if not isinstance(data, dict):
        raise CommerceError("bad_request", "expected a JSON object")
    return data


def api(handler):
    """Turn domain errors and bad input into clean JSON responses."""
    async def wrapped(request: Request):
        try:
            result = await handler(request)
        except CommerceError as e:
            return JSONResponse({"error": e.code, "message": e.message}, status_code=e.status)
        except (ValueError, TypeError, KeyError) as e:
            return JSONResponse({"error": "bad_request", "message": f"bad or missing field: {e}"}, status_code=400)
        return result if not isinstance(result, (dict, list)) else JSONResponse(result)
    return wrapped


def _with_cookie(token: str, request: Request) -> JSONResponse:
    response = JSONResponse({"token": token})
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure,
                        max_age=config.TOKEN_TTL_SECONDS)
    return response


def _throttle(key: str, limit: int = 10, window: int = 60) -> None:
    seen = _attempts[key]
    now = time.time()
    while seen and seen[0] < now - window:
        seen.popleft()
    if len(seen) >= limit:
        raise CommerceError("rate_limited", "too many attempts, wait a minute", 429)
    seen.append(now)


# ---- auth and profile ---------------------------------------------------------------------------

@api
async def signup(request):
    data = await _body(request)
    user_id = auth.create_user(data["email"], data["password"], data)
    return _with_cookie(auth.issue_token(user_id), request)


@api
async def login(request):
    data = await _body(request)
    _throttle(f"login:{request.client.host if request.client else ''}:{data.get('email')}")
    return _with_cookie(auth.issue_token(auth.login(data["email"], data["password"])), request)


@api
async def logout(request):
    if token := _token(request):
        auth.revoke_token(token)
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE)
    return response


@api
async def eval_token(request):
    return {"token": auth.create_eval_user(await _body(request))}


@api
async def me(request):
    user_id = _user(request)
    if request.method == "PUT":
        changes = await _body(request)
        allowed = {"diet", "allergens", "city", "address", "lat", "lng", "budget"}
        _sessions.pop(user_id, None)
        return auth.update_profile(user_id, {k: v for k, v in changes.items() if k in allowed})
    return auth.get_user(user_id)


# ---- commerce -----------------------------------------------------------------------------------

@api
async def restaurants(request):
    q = request.query_params

    def number(name, cast=int):
        return cast(q[name]) if q.get(name) else None

    diet = q.get("diet") or ("veg" if q.get("veg", "").lower() == "true" else None)
    return commerce.search(
        _user(request), query=q.get("q"), cuisine=q.get("cuisine"), diet=diet,
        max_price=number("max_price"), min_price=number("min_price"), min_rating=number("min_rating", float),
        max_eta_minutes=number("max_eta"), min_spice=number("min_spice"), max_spice=number("max_spice"),
        limit=number("limit") or 10)


@api
async def menu(request):
    return commerce.get_menu(_user(request), request.path_params["restaurant_id"], include_blocked=True)


@api
async def cart(request):
    user_id = _user(request)
    if request.method == "DELETE":
        return commerce.clear_cart(user_id)
    if request.method == "POST":
        data = await _body(request)
        return commerce.add_to_cart(user_id, data["dish_id"], int(data.get("quantity", 1)),
                                    data.get("mode", "add"), bool(data.get("replace_cart")))
    return commerce.view_cart(user_id)


@api
async def preview(request):
    data = await _body(request)
    return commerce.preview_order(_user(request), bool(data.get("confirm_high_value")))


@api
async def orders(request):
    user_id = _user(request)
    if request.method == "POST":
        return commerce.place_order(user_id, (await _body(request))["confirmation_id"])
    return commerce.list_orders(user_id)


@api
async def cancel(request):
    await _body(request)
    return commerce.cancel_order(_user(request), request.path_params["order_id"])


@api
async def order_stream(request):
    """Server-sent events: push the user's orders whenever a status changes."""
    user_id = _user(request)

    async def events():
        last, idle = None, 0
        while not await request.is_disconnected():
            current = commerce.list_orders(user_id, limit=5)
            key = [(o["order_id"], o["status"]) for o in current]
            if key != last:
                last, idle = key, 0
                yield f"data: {json.dumps(current)}\n\n"
            elif (idle := idle + 1) % 15 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---- group orders ---------------------------------------------------------------------------------

@api
async def group_host(request):
    user_id = _user(request)
    if request.method == "POST":
        await _body(request)
        return {"token": group.create_link(user_id)}
    return group.additions(user_id)


@api
async def group_join(request):
    """Public: the unguessable link token is the permission, and it only allows adding food."""
    token = request.path_params["token"]
    _throttle(f"group:{request.client.host if request.client else ''}", limit=60)
    if request.method == "POST":
        data = await _body(request)
        return group.add(token, data["name"], data["dish_id"], int(data.get("quantity", 1)),
                         data.get("diet"), data.get("allergens"))
    q = request.query_params
    return group.view(token, q.get("diet"), q.getlist("allergen"))


# ---- Genie ----------------------------------------------------------------------------------------

def _history(user_id: int) -> str:
    past = [o for o in commerce.list_orders(user_id, limit=5) if o["status"] != "CANCELLED"]
    if not past:
        return "none"
    return "; ".join(f"{', '.join(i['name'] + ' (' + i['dish_id'] + ')' for i in o['items'])} "
                     f"from {o['restaurant_name']} ({o['restaurant_id']})" for o in past[:3])


@contextlib.asynccontextmanager
async def mcp_client(token: str, url: str):
    """Genie talks to Twiggy exactly like any other assistant: over MCP with the user's token."""
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            yield client


def root_cause(error: BaseException) -> BaseException:
    """The MCP client's task groups wrap errors in ExceptionGroups; dig out the real one."""
    while isinstance(error, BaseExceptionGroup) and len(error.exceptions) == 1:
        error = error.exceptions[0]
    return error


@api
async def chat(request):
    user_id = _user(request)
    data = await _body(request)
    if data.get("reset"):
        _sessions.pop(user_id, None)
        return {"ok": True}
    text = str(data["message"]).strip()[:1000]
    if not text:
        raise CommerceError("bad_request", "message is empty")
    _throttle(f"chat:{user_id}", limit=30)
    token = _token(request)
    port = request.scope.get("server", ("127.0.0.1", 8000))[1]
    url = os.getenv("MCP_URL") or f"http://127.0.0.1:{port}/mcp"

    async def events():
        async with _locks[user_id]:  # one turn at a time per user
            session = _sessions.setdefault(user_id, Session())
            before = len(session.messages)
            try:
                async with mcp_client(token, url) as client:
                    genie = Genie(request.app.state.llm(), client, auth.get_user(user_id), _history(user_id))
                    async for event in genie.turn(session, text):
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as e:  # the stream has started, so report in-band
                e = root_cause(e)
                del session.messages[before:]  # keep history well-formed
                if not isinstance(e, LLMError):
                    log.exception("chat turn failed")
                message = str(e) if isinstance(e, LLMError) else "Something went wrong. Please try again."
                yield f"data: {json.dumps({'type': 'error', 'text': message})}\n\n"
            yield 'data: {"type": "done"}\n\n'

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def health(_):
    return JSONResponse({"ok": True})


# ---- assembly -------------------------------------------------------------------------------------

async def _simulate():
    while True:
        try:
            commerce.advance_orders()
        except Exception:
            log.exception("simulator tick failed")
        await asyncio.sleep(1)


def create_app(llm_factory=LLM):
    db.init_db()
    app = build_mcp().streamable_http_app(
        stateless_http=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    app.router.routes.extend([
        Route("/health", health),
        Route("/api/signup", signup, methods=["POST"]),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/logout", logout, methods=["POST"]),
        Route("/api/eval/token", eval_token, methods=["POST"]),
        Route("/api/me", me, methods=["GET", "PUT"]),
        Route("/api/restaurants", restaurants),
        Route("/api/restaurants/{restaurant_id}/menu", menu),
        Route("/api/cart", cart, methods=["GET", "POST", "DELETE"]),
        Route("/api/orders/preview", preview, methods=["POST"]),
        Route("/api/orders/stream", order_stream),
        Route("/api/orders", orders, methods=["GET", "POST"]),
        Route("/api/orders/{order_id}/cancel", cancel, methods=["POST"]),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/group", group_host, methods=["GET", "POST"]),
        Route("/api/group/{token}", group_join, methods=["GET", "POST"]),
        Mount("/", StaticFiles(directory=config.ROOT / "web", html=True)),
    ])
    app.state.llm = llm_factory
    inner = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(a):
        async with inner(a):
            task = asyncio.create_task(_simulate())
            try:
                yield
            finally:
                task.cancel()

    app.router.lifespan_context = lifespan
    return app
