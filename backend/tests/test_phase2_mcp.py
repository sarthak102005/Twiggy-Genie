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
