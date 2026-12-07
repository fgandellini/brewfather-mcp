from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from brewfather_mcp.api import BrewfatherClient
from brewfather_mcp.consistency import (
    duplicate_name_problem,
    gravity_problem,
    negative_stock_problem,
    recipe_ingredient_problems,
)
from brewfather_mcp.errors import ErrorCode
from brewfather_mcp.types import InventoryCategory

E = ErrorCode

INVENTORY = {
    InventoryCategory.HOPS: [("h1", "Citra"), ("h2", "Cascade")],
    InventoryCategory.FERMENTABLES: [("f1", "Pale Malt")],
    InventoryCategory.MISCS: [],
    InventoryCategory.YEASTS: [("y1", "US-05")],
}


@pytest.fixture
def client():
    client = AsyncMock(spec=BrewfatherClient)

    async def inventory_list(category, params=None):
        items = [SimpleNamespace(id=i, name=n) for i, n in INVENTORY[category]]
        return SimpleNamespace(root=items)

    client.get_inventory_list.side_effect = inventory_list
    return client


def summary(problems):
    return [(p.code, p.field) for p in problems]


# --- recipe ingredients ------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_ingredients_in_inventory(client):
    data = {
        "hops": [{"_id": "h1", "name": "citra "}, {"_id": "h2", "name": "Cascade"}],
        "fermentables": [{"_id": "f1", "name": "Pale Malt"}],
    }
    assert await recipe_ingredient_problems(client, data) == []


@pytest.mark.asyncio
async def test_reads_only_the_lists_that_are_sent(client):
    await recipe_ingredient_problems(client, {"hops": [{"_id": "h1", "name": "Citra"}], "notes": ""})
    client.get_inventory_list.assert_awaited_once_with(InventoryCategory.HOPS)


@pytest.mark.asyncio
async def test_empty_and_invalid_lists_are_not_read(client):
    data = {"hops": [], "yeasts": "US-05", "fermentables": None}
    assert await recipe_ingredient_problems(client, data) == []
    client.get_inventory_list.assert_not_awaited()


@pytest.mark.asyncio
async def test_every_bad_ingredient_is_reported(client):
    data = {
        "hops": [
            {"_id": "h1", "name": "Citra"},
            {"name": "Mosaic", "amount": 10},
            {"_id": "zz", "name": "Nelson"},
        ],
        "yeasts": [{"_id": "nope", "name": "WLP001"}, "not an object"],
    }
    problems = await recipe_ingredient_problems(client, data)
    assert summary(problems) == [
        (E.INVENTORY_ITEM_NOT_FOUND, 'hops[1]._id (name "Mosaic")'),
        (E.INVENTORY_ITEM_NOT_FOUND, 'hops[2]._id (name "Nelson")'),
        (E.INVENTORY_ITEM_NOT_FOUND, 'yeasts[0]._id (name "WLP001")'),
    ]
    missing, unknown = problems[0], problems[1]
    assert missing.got is None and unknown.got == "zz"
    assert missing.expected == "the _id of an existing hops inventory item"
    assert 'list_inventory(kind="hops", name="Mosaic", in_stock_only=false)' in missing.fix
    assert 'create_inventory_item(kind="hops", ...)' in missing.fix


@pytest.mark.asyncio
async def test_ingredient_without_name(client):
    problems = await recipe_ingredient_problems(client, {"hops": [{"_id": 5}]})
    assert summary(problems) == [(E.INVENTORY_ITEM_NOT_FOUND, "hops[0]._id")]
    assert "name=" not in problems[0].fix


@pytest.mark.asyncio
async def test_name_that_does_not_match_the_inventory_item(client):
    problems = await recipe_ingredient_problems(client, {"hops": [{"_id": "h1", "name": "Mosaic"}]})
    assert summary(problems) == [(E.INVENTORY_ITEM_MISMATCH, "hops[0].name")]
    assert problems[0].got == "Mosaic" and '"Citra"' in problems[0].expected


@pytest.mark.asyncio
async def test_known_id_without_name_is_accepted(client):
    assert await recipe_ingredient_problems(client, {"hops": [{"_id": "h1", "amount": 5}]}) == []


# --- duplicate names (C1) ------------------------------------------------------------


@pytest.mark.asyncio
async def test_duplicate_name(client):
    problem = await duplicate_name_problem(client, InventoryCategory.HOPS, " CITRA")
    assert (problem.code, problem.field, problem.got) == (E.DUPLICATE_ITEM, "name", " CITRA")
    assert 'item_id="h1"' in problem.fix and "h1" in problem.expected


@pytest.mark.asyncio
async def test_new_name(client):
    assert await duplicate_name_problem(client, InventoryCategory.HOPS, "Mosaic") is None


@pytest.mark.asyncio
async def test_renaming_an_item_to_its_own_name(client):
    assert await duplicate_name_problem(client, InventoryCategory.HOPS, "Citra", "h1") is None


# --- negative stock (C4) ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("stock, adjust, refused", [(10.0, -4, False), (10.0, -10, False), (3.0, -4, True), (None, -1, True)])
async def test_negative_stock(client, stock, adjust, refused):
    client.get_inventory_detail.return_value = SimpleNamespace(inventory=stock, name="Citra")
    problem = await negative_stock_problem(client, InventoryCategory.HOPS, "h1", adjust)
    assert (problem is not None) == refused
    if refused:
        assert (problem.code, problem.field, problem.got) == (E.OUT_OF_RANGE, "adjust", adjust)
        assert "allow_negative=true" in problem.fix


@pytest.mark.asyncio
async def test_positive_adjust_reads_nothing(client):
    assert await negative_stock_problem(client, InventoryCategory.HOPS, "h1", 5) is None
    client.get_inventory_detail.assert_not_awaited()


# --- gravities (C5) ----------------------------------------------------------------------


def batch(og, fg):
    return SimpleNamespace(measured_og=og, measured_fg=fg)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body, stored, expected",
    [
        ({"status": "Fermenting"}, None, None),
        ({"measuredOg": 1.050, "measuredFg": 1.010}, None, None),
        ({"measuredOg": 1.010, "measuredFg": 1.050}, None, ("measuredFg", 1.050)),
        ({"measuredFg": 1.060}, batch(1.050, None), ("measuredFg", 1.060)),
        ({"measuredFg": 1.012}, batch(1.050, None), None),
        ({"measuredOg": 1.005}, batch(None, 1.010), ("measuredOg", 1.005)),
        ({"measuredFg": 1.060}, batch(None, None), None),
        ({"measuredOg": 1.050, "measuredFg": None}, None, None),
        ({"measuredFg": None}, None, None),
    ],
)
async def test_gravity(client, body, stored, expected):
    client.get_batch_detail.return_value = stored
    problem = await gravity_problem(client, "b1", body)
    if expected is None:
        assert problem is None
    else:
        assert (problem.code, problem.field, problem.got) == (E.OUT_OF_RANGE, *expected)
    if stored is None:
        client.get_batch_detail.assert_not_awaited()
