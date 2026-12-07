"""Checks that compare a write with the data already in the account.

The API does not check cross-references: a recipe can point at inventory items that
do not exist, and stock can go below zero. These checks read the account (never
write) and return Problems, so a tool can report them together with the field
problems from validation.py. Keep the calls few: at most one list per inventory kind,
or one detail read, per write.
"""

from brewfather_mcp.api import BrewfatherClient
from brewfather_mcp.errors import ErrorCode, Problem
from brewfather_mcp.types import InventoryCategory
from brewfather_mcp.validation import INGREDIENT_ARRAYS


def _same_name(a: object, b: object) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


async def _names_by_id(client: BrewfatherClient, category: InventoryCategory) -> dict[str, str]:
    """All items of one kind, in stock or not."""
    items = await client.get_inventory_list(category)
    return {item.id: item.name for item in items.root}


async def recipe_ingredient_problems(
    client: BrewfatherClient, data: dict[str, object]
) -> list[Problem]:
    """Every ingredient in the lists that are sent must be an inventory item of the same kind.

    Ingredients link to inventory through `_id` (checked live on 2026-12-07). A missing
    or unknown `_id` gives INVENTORY_ITEM_NOT_FOUND; a known `_id` with a different name
    gives INVENTORY_ITEM_MISMATCH. Lists that are not lists of objects are left to
    validation.py.
    """
    problems: list[Problem] = []
    for kind in INGREDIENT_ARRAYS:
        items = data.get(kind)
        if not isinstance(items, list) or not items:
            continue
        names = await _names_by_id(client, InventoryCategory(kind))
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            item_id, name = item.get("_id"), item.get("name")
            path = f"{kind}[{index}]"
            label = f' (name "{name}")' if isinstance(name, str) and name else ""
            if not isinstance(item_id, str) or item_id not in names:
                search = f', name="{name}"' if label else ""
                problems.append(
                    Problem(
                        ErrorCode.INVENTORY_ITEM_NOT_FOUND,
                        field=f"{path}._id{label}",
                        got=item.get("_id"),
                        expected=f"the _id of an existing {kind} inventory item",
                        fix=(
                            f'find it with list_inventory(kind="{kind}"{search}, '
                            "in_stock_only=false) and use its ID; if it does not exist, "
                            f'create it with create_inventory_item(kind="{kind}", ...) '
                            "and retry with the returned ID"
                        ),
                    )
                )
            elif "name" in item and not _same_name(name, names[item_id]):
                problems.append(
                    Problem(
                        ErrorCode.INVENTORY_ITEM_MISMATCH,
                        field=f"{path}.name",
                        got=name,
                        expected=f'"{names[item_id]}", the name of {kind} inventory item {item_id}',
                        fix=(
                            f'use the name "{names[item_id]}", or the _id of the item you meant '
                            f'(list_inventory(kind="{kind}", name=..., in_stock_only=false))'
                        ),
                    )
                )
    return problems


async def duplicate_name_problem(
    client: BrewfatherClient,
    category: InventoryCategory,
    name: str,
    item_id: str | None = None,
) -> Problem | None:
    """A new or renamed item must not have the name of another item of the same kind."""
    names = await _names_by_id(client, category)
    clashes = [i for i, n in names.items() if i != item_id and _same_name(n, name)]
    if not clashes:
        return None
    first = clashes[0]
    return Problem(
        ErrorCode.DUPLICATE_ITEM,
        field="name",
        got=name,
        expected=f"a name that no other {category} item has (existing: {', '.join(clashes)})",
        fix=(
            f'change the existing item instead: update_inventory_item(kind="{category}", '
            f'item_id="{first}", ...) or set_inventory(kind="{category}", item_id="{first}", ...). '
            "For a separate item, use a different name (for example with the year or supplier)"
        ),
    )


async def negative_stock_problem(
    client: BrewfatherClient,
    category: InventoryCategory,
    item_id: str,
    adjust: float,
) -> Problem | None:
    """A stock adjustment must not take the stock below zero."""
    if adjust >= 0:
        return None
    item = await client.get_inventory_detail(category, item_id)
    stock = item.inventory or 0.0
    if stock + adjust >= 0:
        return None
    return Problem(
        ErrorCode.OUT_OF_RANGE,
        field="adjust",
        got=adjust,
        expected=f"at least {-stock:g} (the stock of {item.name!r} is {stock:g})",
        fix=(
            "check the quantity; use amount=0 to empty the stock, or pass "
            "allow_negative=true if the stock really goes below zero"
        ),
    )


async def gravity_problem(
    client: BrewfatherClient, batch_id: str, body: dict[str, object]
) -> Problem | None:
    """The measured FG must not be higher than the measured OG.

    When only one of them is sent, the other one is read from the batch.
    """
    og, fg = body.get("measuredOg"), body.get("measuredFg")
    if og is None and fg is None:
        return None
    if og is None or fg is None:
        if "measuredOg" in body and "measuredFg" in body:
            return None  # one of them is cleared
        batch = await client.get_batch_detail(batch_id)
        og = batch.measured_og if og is None else og
        fg = batch.measured_fg if fg is None else fg
        if og is None or fg is None:
            return None
    if fg <= og:  # type: ignore[operator]
        return None
    sent_fg = "measuredFg" in body
    return Problem(
        ErrorCode.OUT_OF_RANGE,
        field="measuredFg" if sent_fg else "measuredOg",
        got=fg if sent_fg else og,
        expected=(
            f"at most the measured OG ({og})" if sent_fg else f"at least the measured FG ({fg})"
        ),
        fix=(
            "check both gravities: the final gravity cannot be higher than the original "
            "gravity. Send both values in one call if both are wrong"
        ),
    )
