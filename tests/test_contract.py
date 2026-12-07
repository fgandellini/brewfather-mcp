"""Contract tests: they fail the build when a tool breaks a project convention.

- every tool is registered through brewfather_tool (shared error handling);
- every tool has a row in docs/api-coverage.md;
- every error code is documented in CLAUDE.md and produced by a scenario below.

Tools are called through a real MCP client session, so the tests see what a caller
sees: `isError` and the text of the result.
"""

import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from brewfather_mcp import server
from brewfather_mcp.api import BASE_URL, BrewfatherClient
from brewfather_mcp.errors import ErrorCode, is_wrapped

ROOT = Path(__file__).resolve().parent.parent
TOOLS = {tool.name: tool for tool in server.mcp._tool_manager.list_tools()}

# Tools that never call the Brewfather API, so they cannot fail on an API error.
NO_API_TOOLS = {"list_inventory_categories"}


def error_codes(text: str) -> list[str]:
    return re.findall(r"^ERROR ([A-Z_]+)$", text, re.M)


async def call(name: str, arguments: dict) -> tuple[bool, str]:
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        result = await session.call_tool(name, arguments)
    return bool(result.isError), "\n".join(c.text for c in result.content if c.type == "text")


def dummy_arguments(tool) -> dict:
    """The smallest arguments that pass the input schema of a tool."""
    values = {"string": "x1", "number": 1, "integer": 1, "boolean": True, "object": {"notes": "x"}}
    arguments = {}
    for name in tool.parameters.get("required", []):
        schema = tool.parameters["properties"][name]
        kind = schema.get("type") or schema["anyOf"][0]["type"]
        arguments[name] = "hops" if name == "kind" else values[kind]
    return arguments


def failing_client() -> AsyncMock:
    client = AsyncMock(spec=BrewfatherClient)
    for name, member in inspect.getmembers(BrewfatherClient, inspect.iscoroutinefunction):
        getattr(client, name).side_effect = RuntimeError("boom")
    return client


# --- every tool uses the shared error handling ----------------------------------------


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_tool_is_registered_with_error_wrapper(name):
    assert is_wrapped(TOOLS[name].fn), (
        f"tool {name} is not wrapped: register it with @brewfather_tool, not @mcp.tool"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(TOOLS))
async def test_tool_failure_is_a_formatted_tool_error(name):
    with patch("brewfather_mcp.server.brewfather_client", failing_client()):
        is_error, text = await call(name, dummy_arguments(TOOLS[name]))
    if name in NO_API_TOOLS:
        assert not is_error
        return
    assert is_error, f"{name} returned a normal result on failure: {text[:200]}"
    codes = error_codes(text)
    assert codes, f"{name} error is not in the shared format: {text[:200]}"
    assert set(codes) <= set(ErrorCode)


# --- every tool is in docs/api-coverage.md ---------------------------------------------


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_tool_is_in_coverage_doc(name):
    coverage = (ROOT / "docs" / "api-coverage.md").read_text()
    assert f"`{name}`" in coverage, f"add a row for {name} to docs/api-coverage.md"


# --- every error code is documented and produced -----------------------------------------


def _error_handling_section() -> str:
    text = (ROOT / "CLAUDE.md").read_text()
    match = re.search(r"^## Error handling\n(.*?)(?=^## )", text, re.M | re.S)
    assert match, "CLAUDE.md needs an '## Error handling' section"
    return match.group(1)


@pytest.mark.parametrize("code", list(ErrorCode))
def test_error_code_is_documented(code):
    assert f"`{code}`" in _error_handling_section(), f"document {code} in CLAUDE.md"


def _items(*pairs):
    items = []
    for item_id, name in pairs:
        item = SimpleNamespace(id=item_id, name=name)
        items.append(item)
    return SimpleNamespace(root=items)


def _inventory(*pairs):
    def setup(client):
        client.get_inventory_list.return_value = _items(*pairs)

    return setup


HOP = {"_id": "h1", "name": "Citra", "amount": 20}

# code -> (tool, arguments, setup of a mocked client)
MOCK_SCENARIOS = {
    ErrorCode.INVALID_FIELD: ("list_inventory", {"kind": "grains"}, None),
    ErrorCode.UNKNOWN_FIELD: (
        "update_inventory_item", {"kind": "hops", "item_id": "h1", "fields": {"alphaa": 1}}, None,
    ),
    ErrorCode.MISSING_FIELD: ("update_batch", {"batch_id": "b1"}, None),
    ErrorCode.OUT_OF_RANGE: ("update_batch", {"batch_id": "b1", "measuredOg": 2.0}, None),
    ErrorCode.CONFLICT: (
        "set_inventory", {"kind": "hops", "item_id": "h1", "amount": 1, "adjust": 1}, None,
    ),
    ErrorCode.INVENTORY_ITEM_NOT_FOUND: (
        "update_recipe", {"recipe_id": "r1", "fields": {"hops": [HOP]}}, _inventory(),
    ),
    ErrorCode.INVENTORY_ITEM_MISMATCH: (
        "update_recipe", {"recipe_id": "r1", "fields": {"hops": [HOP]}}, _inventory(("h1", "Mosaic")),
    ),
    ErrorCode.DUPLICATE_ITEM: (
        "create_inventory_item", {"kind": "hops", "name": "Citra"}, _inventory(("h1", "Citra")),
    ),
}

# code -> HTTP status of the Brewfather API (real client, mocked HTTP)
HTTP_SCENARIOS = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.API_REJECTED: 400,
    ErrorCode.AUTH_FAILED: 401,
    ErrorCode.PERMISSION_DENIED: 403,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.API_ERROR: 503,
}


def test_every_error_code_has_a_scenario():
    missing = set(ErrorCode) - set(MOCK_SCENARIOS) - set(HTTP_SCENARIOS)
    assert not missing, f"add a scenario for {sorted(missing)} in tests/test_contract.py"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", sorted(MOCK_SCENARIOS))
async def test_validation_and_consistency_codes(code):
    name, arguments, setup = MOCK_SCENARIOS[code]
    client = AsyncMock(spec=BrewfatherClient)
    client.get_inventory_list.return_value = _items()
    client.get_batch_detail.return_value = SimpleNamespace(measured_og=None, measured_fg=None)
    if setup:
        setup(client)
    with patch("brewfather_mcp.server.brewfather_client", client):
        is_error, text = await call(name, arguments)
    assert is_error and code in error_codes(text), text


@pytest.mark.asyncio
@pytest.mark.parametrize("code", sorted(HTTP_SCENARIOS))
async def test_http_codes(code, monkeypatch, respx_mock):
    monkeypatch.setenv("BREWFATHER_API_USER_ID", "user")
    monkeypatch.setenv("BREWFATHER_API_KEY", "key")
    respx_mock.get(f"{BASE_URL}/recipes/r1").mock(
        return_value=httpx.Response(HTTP_SCENARIOS[code], text="message from the API")
    )
    with patch("brewfather_mcp.server.brewfather_client", BrewfatherClient()):
        is_error, text = await call("get_recipe_detail", {"recipe_id": "r1"})
    assert is_error and error_codes(text) == [code], text
