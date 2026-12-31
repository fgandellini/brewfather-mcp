"""Errors that MCP tools return to the caller.

Every tool is wrapped with `tool_errors`. A tool reports a problem by raising
`BrewfatherError` with one or more `Problem`s; the wrapper turns it into an MCP tool
error (`isError: true`) whose text has the same format for every tool:

    ERROR INVENTORY_ITEM_NOT_FOUND
    field: hops[2]._id (name "Citra")
    got: "abc123"
    expected: the _id of an existing hops inventory item
    fix: create it with create_inventory_item(kind="hops", ...) and retry with the returned ID

Any other exception is logged with its traceback and returned as API_ERROR.
See "Error handling" in CLAUDE.md.
"""

import functools
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import ValidationError

logger = logging.getLogger(__name__)

MAX_VALUE_LENGTH = 300
_WRAPPED_MARK = "__brewfather_tool_errors__"


class ErrorCode(StrEnum):
    INVALID_FIELD = "INVALID_FIELD"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    MISSING_FIELD = "MISSING_FIELD"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    CONFLICT = "CONFLICT"
    INVENTORY_ITEM_NOT_FOUND = "INVENTORY_ITEM_NOT_FOUND"
    INVENTORY_ITEM_MISMATCH = "INVENTORY_ITEM_MISMATCH"
    DUPLICATE_ITEM = "DUPLICATE_ITEM"
    NOT_FOUND = "NOT_FOUND"
    API_REJECTED = "API_REJECTED"
    AUTH_FAILED = "AUTH_FAILED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    RATE_LIMITED = "RATE_LIMITED"
    API_ERROR = "API_ERROR"


UNSET: Any = object()  # marks "no got line"; None means the caller sent null


@dataclass(frozen=True)
class Problem:
    """One thing that is wrong. Leave out what does not apply; `got=None` shows null."""

    code: ErrorCode
    field: str | None = None
    got: Any = UNSET
    expected: str | None = None
    fix: str | None = None


class BrewfatherError(Exception):
    """One or more problems, reported together so the caller can fix them in one retry."""

    def __init__(self, problems: Problem | list[Problem]):
        self.problems = [problems] if isinstance(problems, Problem) else list(problems)
        if not self.problems:
            raise ValueError("BrewfatherError needs at least one problem")
        super().__init__(format_error(self))

    @property
    def codes(self) -> list[ErrorCode]:
        return [p.code for p in self.problems]


def show_value(value: Any) -> str:
    """Show a value as JSON when possible, cut to a readable length."""
    try:
        text = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) > MAX_VALUE_LENGTH:
        text = text[:MAX_VALUE_LENGTH] + "..."
    return text


def _format_problem(problem: Problem) -> str:
    lines = [f"ERROR {problem.code}"]
    if problem.field is not None:
        lines.append(f"field: {problem.field}")
    if problem.got is not UNSET:
        lines.append(f"got: {show_value(problem.got)}")
    if problem.expected is not None:
        lines.append(f"expected: {problem.expected}")
    if problem.fix is not None:
        lines.append(f"fix: {problem.fix}")
    return "\n".join(lines)


def format_error(error: BrewfatherError) -> str:
    blocks = [_format_problem(p) for p in error.problems]
    if len(blocks) == 1:
        return blocks[0]
    header = f"{len(blocks)} problems. Fix all of them, then retry once."
    return "\n\n".join([header, *blocks])


class UnreadableResponse(Exception):
    """A response that failed validation, with its raw data to name the bad items."""

    def __init__(self, error: ValidationError, data: Any):
        self.error = error
        self.data = data
        super().__init__(str(error))


def _item_label(items: list, index: int) -> str:
    """Name a list item; keep the index when the name is missing or not unique."""
    names = [i.get("name") if isinstance(i, dict) else None for i in items]
    name = names[index]
    if not isinstance(name, str) or not name.strip():
        return str(index)
    return f"{name}, index {index}" if names.count(name) > 1 else name


def _field_path(loc: tuple[int | str, ...], data: Any) -> str:
    """Show a pydantic location as a path, with item names from the raw data."""
    path = ""
    for part in loc:
        if isinstance(part, int):
            known = isinstance(data, list) and part < len(data)
            path += f"[{_item_label(data, part) if known else part}]"
            data = data[part] if known else None
        else:
            path += f".{part}"
            data = data.get(part) if isinstance(data, dict) else None
    return path.lstrip(".")


def unexpected_error(error: Exception) -> BrewfatherError:
    """Describe an exception that no tool expected, as API_ERROR."""
    if isinstance(error, httpx.TransportError):
        return BrewfatherError(
            Problem(
                ErrorCode.API_ERROR,
                got=f"{type(error).__name__}: {error}",
                expected="a response from the Brewfather API",
                fix="the server could not reach the Brewfather API; retry in a minute",
            )
        )
    data = None
    if isinstance(error, UnreadableResponse):
        error, data = error.error, error.data
    if isinstance(error, ValidationError):
        fields = [f"{_field_path(e['loc'], data)} ({e['type']})" for e in error.errors()[:3]]
        return BrewfatherError(
            Problem(
                ErrorCode.API_ERROR,
                got=f"{error.error_count()} field(s) with an unexpected format: {', '.join(fields)}",
                expected="a response in the format that the MCP knows",
                fix=(
                    "Brewfather sent a response that the MCP could not read; do not retry. "
                    "Tell the user: the server log has the details"
                ),
            )
        )
    return BrewfatherError(
        Problem(
            ErrorCode.API_ERROR,
            got=f"{type(error).__name__}: {error}",
            fix="retry once; if it fails again, tell the user (the server log has the traceback)",
        )
    )


def tool_errors[**P](
    fn: Callable[P, Awaitable[str]],
) -> Callable[P, Awaitable[str]]:
    """Turn every exception of a tool into a formatted MCP tool error."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> str:
        try:
            return await fn(*args, **kwargs)
        except BrewfatherError as error:
            logger.info("%s returned %s", fn.__name__, [str(c) for c in error.codes])
            # The SDK puts "Error executing tool <name>: " before the text; start a new line.
            raise ToolError("\n" + format_error(error)) from error
        except Exception as error:
            logger.exception("Unexpected error in tool %s", fn.__name__)
            raise ToolError("\n" + format_error(unexpected_error(error))) from error

    setattr(wrapper, _WRAPPED_MARK, True)
    return wrapper


def is_wrapped(fn: Callable[..., Any]) -> bool:
    return getattr(fn, _WRAPPED_MARK, False)
