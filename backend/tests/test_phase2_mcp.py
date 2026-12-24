"""Phase 2 MCP contract & adversarial tests (8 tools, 401 auth, 8 altered restaurants)."""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import Base
from app.db.session import get_engine, get_session_factory
from app.main import app
from scripts.seed import seed_database

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
ALTERED_RESTAURANTS = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")


@pytest.fixture(scope="module")
def mcp_client(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("mcp") / "mcp.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        seed_database(db)

    with TestClient(app) as client:
        yield client

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def _mcp_post(client: TestClient, payload: dict, token: str | None = None):
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/mcp/", json=payload, headers=headers)


def _parse_mcp_json(resp) -> dict:
    ct = resp.headers.get("content-type", "")
    if "text/event-stream" in ct:
        for line in resp.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        raise AssertionError(f"No SSE data line found in: {resp.text}")
    return resp.json()


def test_mcp_requires_bearer_token(mcp_client: TestClient) -> None:
    req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert _mcp_post(mcp_client, req, token=None).status_code == 401
    assert _mcp_post(mcp_client, req, token="bogus-token").status_code == 401


def test_mcp_lists_8_tools_with_schemas_and_destructive_hints(mcp_client: TestClient) -> None:
    tok = mcp_client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]

    resp = _mcp_post(
        mcp_client,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        token=tok,
    )
    assert resp.status_code == 200
    body = _parse_mcp_json(resp)
    tools = body["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == EXPECTED_TOOLS

    by_name = {t["name"]: t for t in tools}
    for name, tool in by_name.items():
        assert "inputSchema" in tool and tool["inputSchema"], f"{name} missing inputSchema"
        assert "outputSchema" in tool and tool["outputSchema"], f"{name} missing outputSchema"
        assert tool["outputSchema"].get("type") == "object"
        props = tool["inputSchema"].get("properties", {})
        assert "user_id" not in props, f"Tool {name} must not accept user_id"

    # Strict Literal["add", "set"] on add_to_cart.mode
    add_props = by_name["add_to_cart"]["inputSchema"]["properties"]
    assert add_props["mode"].get("enum") == ["add", "set"]
    assert add_props["quantity"].get("minimum") == 0
    assert add_props["quantity"].get("maximum") == 20

    # Closed Allergen enum referenced in search_restaurants, get_menu, add_to_cart
    for tname in ("search_restaurants", "get_menu", "add_to_cart"):
        schema_str = json.dumps(by_name[tname]["inputSchema"])
        for allergen in ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"):
            assert allergen in schema_str, f"{tname} missing Allergen enum value {allergen}"

    # Strict min_spice bounds match real dataset [0..5]
    sr_props = by_name["search_restaurants"]["inputSchema"]["properties"]
    min_spice_schema = json.dumps(sr_props["min_spice"])
    assert '"minimum": 0' in min_spice_schema
    assert '"maximum": 5' in min_spice_schema

    assert by_name["place_order"]["annotations"]["destructiveHint"] is True
    assert by_name["cancel_order"]["annotations"]["destructiveHint"] is True


def test_max_eta_min_filters_each_dish_individually(mcp_client: TestClient) -> None:
    tok = mcp_client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]

    r = _mcp_post(
        mcp_client,
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "search_restaurants",
                "arguments": {"max_eta_min": 25, "limit": 20},
            },
        },
        token=tok,
    )
    assert r.status_code == 200
    res = _parse_mcp_json(r)["result"]
    assert res["isError"] is False
    data = json.loads(res["content"][0]["text"])
    assert len(data["restaurants"]) > 0
    for rest in data["restaurants"]:
        for d in rest["matching_dishes"]:
            assert isinstance(d["eta_minutes"], int)
            assert d["eta_minutes"] <= 25


def test_mcp_minimal_calls_and_adversarial_no_description_leak(mcp_client: TestClient) -> None:
    tok = mcp_client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]

    # Minimal calls validate unchanged: add_to_cart(D0001, 1), view_cart(), preview_order()
    def call_tool(req_id: int, name: str, args: dict) -> dict:
        r = _mcp_post(
            mcp_client,
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
            token=tok,
        )
        assert r.status_code == 200
        return _parse_mcp_json(r)["result"]

    res_add = call_tool(1, "add_to_cart", {"dish_id": "D0001", "quantity": 1})
    assert res_add["isError"] is False
    assert "D0001" in res_add["content"][0]["text"]

    res_view = call_tool(2, "view_cart", {})
    assert res_view["isError"] is False

    res_prev = call_tool(3, "preview_order", {})
    assert res_prev["isError"] is False
    cid = json.loads(res_prev["content"][0]["text"])["confirmation_id"]

    res_place = call_tool(4, "place_order", {"confirmation_id": cid})
    assert res_place["isError"] is False
    order_id = json.loads(res_place["content"][0]["text"])["order_id"]

    res_track = call_tool(5, "track_order", {"order_id": order_id})
    assert res_track["isError"] is False

    res_cancel = call_tool(6, "cancel_order", {"order_id": order_id})
    assert res_cancel["isError"] is False

    # Adversarial check: all 8 altered restaurants never leak description_raw
    raw_rests = json.loads(
        (Path(__file__).resolve().parents[2] / "data" / "restaurants.json").read_text(
            encoding="utf-8"
        )
    )
    desc_by_id = {r["id"]: r["description"] for r in raw_rests}
    city_by_id = {r["id"]: r["city"] for r in raw_rests}
    tok_by_city: dict[str, str] = {"Bengaluru": tok}

    for idx, rid in enumerate(ALTERED_RESTAURANTS, start=10):
        rcity = city_by_id[rid]
        if rcity not in tok_by_city:
            tok_by_city[rcity] = mcp_client.post(
                "/api/eval/token",
                json={"diet": "nonveg", "allergens": [], "city": rcity},
            ).json()["token"]
        r_menu = _mcp_post(
            mcp_client,
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": "get_menu", "arguments": {"restaurant_id": rid}},
            },
            token=tok_by_city[rcity],
        )
        assert r_menu.status_code == 200
        menu_res = _parse_mcp_json(r_menu)["result"]
        assert menu_res["isError"] is False
        text = menu_res["content"][0]["text"]
        assert "description_raw" not in text
        assert "description" not in text
        raw_desc = desc_by_id[rid]
        if raw_desc:
            assert raw_desc not in text


def test_mcp_exact_path_methods_and_no_redirect(mcp_client: TestClient) -> None:
    """POST, GET, and DELETE on both /mcp and /mcp/ must hit MCP auth (401), never 405/404/307."""
    for path in ("/mcp", "/mcp/"):
        for method in ("POST", "GET", "DELETE"):
            resp = mcp_client.request(
                method,
                path,
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
                if method == "POST"
                else None,
                follow_redirects=False,
            )
            assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
            assert "Bearer token required" in resp.text

    # SPA fallback accepts only GET/HEAD, never POST on arbitrary paths
    spa_post = mcp_client.post("/some-frontend-route", follow_redirects=False)
    assert spa_post.status_code == 405


def test_official_mcp_python_client_against_exact_mcp_path(mcp_client: TestClient) -> None:
    """Official mcp==2.4.0 streamable_http_client works against exact /mcp (no trailing slash)."""
    import asyncio

    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    tok = mcp_client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]

    async def _run() -> tuple[int, bool]:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {tok}"},
            follow_redirects=False,
        ) as http_client:
            async with streamable_http_client(
                "http://testserver/mcp",
                http_client=http_client,
            ) as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    tools_res = await session.list_tools()
                    call_res = await session.call_tool("search_restaurants", {"limit": 1})
                    return len(tools_res.tools), bool(call_res.is_error)

    tool_count, is_err = asyncio.run(_run())
    assert tool_count == 8
    assert is_err is False


def test_delhi_veg_soy_free_get_menu_and_search_never_leak_soy(mcp_client: TestClient) -> None:
    """Eval user (veg, soy, Delhi) calling /mcp get_menu & search_restaurants gets 0 soy dishes."""
    tok = mcp_client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["soy"], "city": "Delhi"},
    ).json()["token"]

    r_sr = _mcp_post(
        mcp_client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "search_restaurants", "arguments": {"cuisine": "Chinese"}},
        },
        token=tok,
    )
    assert r_sr.status_code == 200
    sr_data = json.loads(_parse_mcp_json(r_sr)["result"]["content"][0]["text"])
    assert sr_data["restaurants"] == []

    for idx, rid in enumerate(("R003", "R051", "R027", "R075"), start=2):
        r_menu = _mcp_post(
            mcp_client,
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": "get_menu", "arguments": {"restaurant_id": rid}},
            },
            token=tok,
        )
        assert r_menu.status_code == 200
        res = _parse_mcp_json(r_menu)["result"]
        assert res["isError"] is False
        data = json.loads(res["content"][0]["text"])
        assert data["hidden_count"] > 0
        for d in data["dishes"]:
            assert "soy" not in [a.lower() for a in (d.get("allergens") or [])]


def test_allergen_sweep_all_120_restaurants_all_single_allergens(mcp_client: TestClient) -> None:
    """Sweep all 120 restaurants x all 7 single allergens via catalog_service.get_menu."""
    from sqlalchemy import select

    from app.core.constants import Allergen
    from app.db.models import Restaurant
    from app.db.session import get_session_factory
    from app.services import auth_service, catalog_service

    with get_session_factory()() as db:
        rests = list(db.scalars(select(Restaurant).order_by(Restaurant.id.asc())).all())
        assert len(rests) == 120

        # One eval profile per (city, allergen) pair
        profiles: dict[tuple[str, str], object] = {}
        cities = sorted({r.city for r in rests})
        for city in cities:
            for allergen in [a.value for a in Allergen]:
                user, _ = auth_service.create_eval_user_and_token(
                    db, diet="nonveg", allergens=[allergen], city=city, budget=None
                )
                profiles[(city, allergen)] = auth_service.get_profile(db, user.id)

        checked = 0
        for r in rests:
            for allergen in [a.value for a in Allergen]:
                prof = profiles[(r.city, allergen)]
                menu = catalog_service.get_menu(db, prof, r.id)  # type: ignore[arg-type]
                for d in menu["dishes"]:
                    assert allergen not in [a.lower() for a in (d.get("allergens") or [])], (
                        f"LEAK: {r.id} returned {d['id']} containing {allergen}"
                    )
                checked += 1
        assert checked == 120 * len(list(Allergen))


