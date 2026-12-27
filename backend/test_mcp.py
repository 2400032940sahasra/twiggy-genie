import asyncio
import json
import os
import urllib.error
import urllib.request
import uuid

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


API_URL = os.getenv("TWIGGY_API_URL", "http://127.0.0.1:8000").rstrip("/")
MCP_URL = os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8001/mcp")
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


def api_request(path, body=None, token=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        API_URL + path, data=data, headers=headers
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def tool_json(result):
    if result.isError:
        raise AssertionError(f"MCP tool returned an error: {result.content}")
    if result.structuredContent:
        return result.structuredContent
    for item in result.content:
        if getattr(item, "type", None) == "text":
            try:
                return json.loads(item.text)
            except json.JSONDecodeError:
                continue
    raise AssertionError("MCP tool did not return JSON data")


def assert_bearer_required():
    request = urllib.request.Request(MCP_URL, headers={
        "Accept": "application/json, text/event-stream"
    })
    try:
        urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            return
        raise AssertionError(
            f"Unauthenticated MCP request returned HTTP {error.code}"
        ) from error
    raise AssertionError("MCP accepted a request without bearer authentication")


async def main():
    assert_bearer_required()
    email = f"mcp-test-{uuid.uuid4().hex}@example.test"
    account = api_request(
        "/api/auth/signup",
        {
            "email": email,
            "password": "Mcp-test-password-2026",
            "profile": {
                "diet": "nonveg",
                "allergens": [],
                "city": "Bengaluru",
                "budget": 500,
            },
        },
    )
    token = account["token"]
    headers = {"Authorization": f"Bearer {token}"}

    async with streamablehttp_client(MCP_URL, headers=headers) as (
        read_stream,
        write_stream,
        _,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            actual_tools = {tool.name for tool in tools.tools}
            if actual_tools != EXPECTED_TOOLS:
                raise AssertionError(
                    f"Expected exactly {EXPECTED_TOOLS}, got {actual_tools}"
                )

            tool_json(await session.call_tool(
                "search_restaurants",
                {"city": "Bengaluru", "open_only": True},
            ))
            tool_json(await session.call_tool(
                "get_menu", {"restaurant_id": "R001"}
            ))

            dishes = api_request(
                "/search/dishes?city=Bengaluru&diet=nonveg&max_price=500",
                token=token,
            )["dishes"]
            if not dishes:
                raise AssertionError("No matching dish available for MCP test")
            dish_id = dishes[0]["id"]

            tool_json(await session.call_tool(
                "add_to_cart", {"dish_id": dish_id, "quantity": 1}
            ))
            tool_json(await session.call_tool("view_cart", {}))
            preview = tool_json(await session.call_tool("preview_order", {}))
            if preview.get("requires_extra_confirmation"):
                preview = tool_json(await session.call_tool(
                    "preview_order", {"allow_over_2000": True}
                ))
            order = tool_json(await session.call_tool(
                "place_order",
                {
                    "confirmation_id": preview["confirmation_id"],
                    "user_confirmed": True,
                },
            ))
            tool_json(await session.call_tool(
                "track_order", {"order_id": order["order_id"]}
            ))
            tool_json(await session.call_tool(
                "cancel_order", {"order_id": order["order_id"]}
            ))

    print("PASS: authenticated Streamable HTTP MCP session and all eight tools")


if __name__ == "__main__":
    asyncio.run(main())
