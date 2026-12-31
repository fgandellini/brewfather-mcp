import logging

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, ValidationError

from brewfather_mcp.errors import (
    BrewfatherError,
    ErrorCode,
    Problem,
    UnreadableResponse,
    format_error,
    is_wrapped,
    tool_errors,
    unexpected_error,
)


def test_format_single_problem():
    error = BrewfatherError(
        Problem(
            ErrorCode.INVENTORY_ITEM_NOT_FOUND,
            field='hops[2]._id (name "Citra")',
            got="abc123",
            expected="the _id of an existing hops inventory item",
            fix="create it with create_inventory_item(kind=\"hops\", ...)",
        )
    )
    assert format_error(error) == (
        "ERROR INVENTORY_ITEM_NOT_FOUND\n"
        'field: hops[2]._id (name "Citra")\n'
        'got: "abc123"\n'
        "expected: the _id of an existing hops inventory item\n"
        'fix: create it with create_inventory_item(kind="hops", ...)'
    )
    assert str(error) == format_error(error)


def test_format_leaves_out_empty_lines_but_shows_null():
    text = format_error(BrewfatherError(Problem(ErrorCode.MISSING_FIELD, got=None)))
    assert text == "ERROR MISSING_FIELD\ngot: null"


def test_format_values():
    def got_line(value):
        return format_error(BrewfatherError(Problem(ErrorCode.INVALID_FIELD, got=value)))

    assert got_line(1.5).endswith("got: 1.5")
    assert got_line(True).endswith("got: true")
    assert got_line(["a", 1]).endswith('got: ["a", 1]')
    assert got_line(float("nan")).endswith("got: NaN")
    assert got_line(object()).count("got: ") == 1  # not JSON: shown as text
    long_text = got_line("x" * 1000)
    assert len(long_text) < 500 and long_text.endswith("...")


def test_format_several_problems():
    error = BrewfatherError(
        [
            Problem(ErrorCode.UNKNOWN_FIELD, field="colour"),
            Problem(ErrorCode.OUT_OF_RANGE, field="measuredOg", got=2.0),
        ]
    )
    text = format_error(error)
    assert text.startswith("2 problems. Fix all of them, then retry once.\n\n")
    assert "ERROR UNKNOWN_FIELD\nfield: colour\n\nERROR OUT_OF_RANGE" in text
    assert error.codes == [ErrorCode.UNKNOWN_FIELD, ErrorCode.OUT_OF_RANGE]


def test_error_needs_a_problem():
    with pytest.raises(ValueError):
        BrewfatherError([])


@pytest.mark.asyncio
async def test_wrapper_formats_brewfather_errors():
    @tool_errors
    async def tool(x: int) -> str:
        raise BrewfatherError(Problem(ErrorCode.NOT_FOUND, field="recipe ID", got="r1"))

    with pytest.raises(ToolError) as caught:
        await tool(1)
    assert str(caught.value) == '\nERROR NOT_FOUND\nfield: recipe ID\ngot: "r1"'
    assert is_wrapped(tool)


@pytest.mark.asyncio
async def test_wrapper_returns_results_and_keeps_signature():
    @tool_errors
    async def tool(x: int, name: str = "a") -> str:
        """Doc."""
        return f"{x}{name}"

    assert await tool(1, name="b") == "1b"
    assert tool.__name__ == "tool" and tool.__doc__ == "Doc."
    import inspect

    assert list(inspect.signature(tool).parameters) == ["x", "name"]


@pytest.mark.asyncio
async def test_wrapper_turns_unexpected_errors_into_api_error(caplog):
    @tool_errors
    async def tool() -> str:
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR, logger="brewfather_mcp.errors"):
        with pytest.raises(ToolError) as caught:
            await tool()
    text = str(caught.value)
    assert "ERROR API_ERROR" in text and "RuntimeError: boom" in text
    assert "fix: " in text
    assert caplog.records[0].exc_info is not None  # traceback is logged


@pytest.mark.asyncio
async def test_wrapper_explains_network_errors():
    @tool_errors
    async def tool() -> str:
        raise httpx.ConnectError("no route")

    with pytest.raises(ToolError) as caught:
        await tool()
    assert "could not reach the Brewfather API" in str(caught.value)


@pytest.mark.asyncio
async def test_wrapper_explains_unexpected_response_shape():
    class Item(BaseModel):
        x: int

    class Model(BaseModel):
        items: list[Item]

    @tool_errors
    async def tool() -> str:
        Model.model_validate({"items": [{"x": 1}, {"x": "not a number"}, {}]})
        return "unreachable"

    with pytest.raises(ToolError) as caught:
        await tool()
    text = str(caught.value)
    assert "response that the MCP could not read" in text
    assert "2 field(s) with an unexpected format: items[1].x (int_parsing), items[2].x (missing)" in text


def test_unwrapped_function_is_detected():
    async def tool() -> str:
        return ""

    assert not is_wrapped(tool)


def _unreadable(miscs: list) -> str:
    class Misc(BaseModel):
        amount: float

    class Batch(BaseModel):
        batchMiscs: list[Misc]

    data = {"batchMiscs": miscs}
    with pytest.raises(ValidationError) as caught:
        Batch.model_validate(data)
    return format_error(unexpected_error(UnreadableResponse(caught.value, data)))


@pytest.mark.parametrize(
    "miscs, field",
    [
        ([{"name": "Gelatin"}], "batchMiscs[Gelatin].amount (missing)"),
        ([{"name": "Gelatin", "amount": "x"}], "batchMiscs[Gelatin].amount (float_parsing)"),
        ([{"name": "Salt", "amount": 1}, {}], "batchMiscs[1].amount (missing)"),
        ([{"name": "Salt", "amount": 1}, {"name": ""}], "batchMiscs[1].amount (missing)"),
        ([{"name": "Salt", "amount": 1}, {"name": "Salt"}], "batchMiscs[Salt, index 1].amount (missing)"),
        ([{"name": "Salt", "amount": 1}, "text"], "batchMiscs[1] (model_type)"),
    ],
)
def test_unreadable_response_names_the_item(miscs, field):
    assert f"unexpected format: {field}" in _unreadable(miscs)
