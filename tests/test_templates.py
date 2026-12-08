import re
from unittest.mock import AsyncMock, patch

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from brewfather_mcp import templates
from brewfather_mcp.api import BrewfatherClient
from brewfather_mcp.server import create_recipe, list_recipe_templates
from brewfather_mcp.types import RecipeList

# The shape of the real "Beer Template" (read 2026-12-08), shortened
BEER_TEMPLATE = {
    "_id": "t-beer", "_rev": "rev1", "_created": {"_seconds": 1, "_nanoseconds": 0},
    "_timestamp_ms": 1796724988231, "_version": "3.1.6", "_type": "recipe", "_uid": "user",
    "name": "Beer Template", "type": "All Grain", "batchSize": 15, "boilTime": 60,
    "efficiency": 72, "fgFormula": "normal", "ibuFormula": "tinseth",
    "defaults": {"preferred": "metric", "color": "ebc"}, "folderRefs": ["recipe_root_folder"],
    "searchTags": ["template", "house"], "public": False, "createdAt": "2026-12-08T09:00:00Z",
    "equipment": {"name": "DevHops Grainfather G30", "batchSize": 15, "boilTime": 60,
                  "efficiency": 72, "spargeWaterOverflow": "Top-Up"},
    "water": {"source": {"name": "Lauretana Naturale", "calcium": 1.5}, "mashPh": 5.4},
    "mash": {"name": "High fermentability", "steps": []},
    "fermentation": {"name": "Ale", "steps": []},
    "og": 1.0, "ibu": 0, "color": 0, "nutrition": {"calories": {"total": -0.4}},
    "styleOg": 0, "data": {"strikeTemp": None}, "primaryTemp": 20,
    "fermentables": [], "hops": [], "miscs": [], "yeasts": [],
}

RECIPES = [
    {"_id": "t-beer", "name": "Beer Template", "type": "All Grain",
     "equipment": {"name": "DevHops Grainfather G30"}, "searchTags": ["template"]},
    {"_id": "t-water", "name": "Hop Water Template", "type": "All Grain",
     "equipment": {"name": "Hop Water Equipment"}, "searchTags": ["Template "]},
    {"_id": "r1", "name": "Canary", "type": "All Grain", "searchTags": ["IPA"]},
    {"_id": "r2", "name": "Untagged", "type": "All Grain", "searchTags": None},
]


def error_codes(text: str) -> list[str]:
    return re.findall(r"^ERROR ([A-Z_]+)$", text, re.M)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv(templates.DEFAULT_TEMPLATE_SETTING, raising=False)
    client = AsyncMock(spec=BrewfatherClient)
    client.get_recipes_list.return_value = RecipeList.model_validate(RECIPES)
    client.get_recipe_data.return_value = BEER_TEMPLATE
    client.create_recipe.return_value = '{"id": "new1"}'
    with patch("brewfather_mcp.server.brewfather_client", client):
        yield client


# --- finding templates ---

@pytest.mark.asyncio
async def test_templates_are_the_tagged_recipes(client):
    found = await templates.list_templates(client)
    assert [t.name for t in found] == ["Beer Template", "Hop Water Template"]
    query = client.get_recipes_list.call_args.args[0]
    assert query.include == ["searchTags"]  # one list call, tags included


@pytest.mark.asyncio
async def test_find_template_ignores_case(client):
    assert (await templates.find_template(client, "hop water TEMPLATE ")).id == "t-water"


@pytest.mark.asyncio
async def test_untagged_recipe_is_not_a_template(client):
    with pytest.raises(Exception) as caught:
        await templates.find_template(client, "Canary")
    problem = caught.value.problems[0]
    assert problem.code == "NOT_FOUND" and problem.field == "template"
    assert "'Beer Template', 'Hop Water Template'" in problem.expected


@pytest.mark.asyncio
async def test_no_templates_at_all(client):
    client.get_recipes_list.return_value = RecipeList.model_validate(RECIPES[2:])
    with pytest.raises(Exception) as caught:
        await templates.find_template(client, "Beer Template")
    assert "no recipe has the tag 'template'" in caught.value.problems[0].expected


@pytest.mark.asyncio
async def test_two_templates_with_one_name_conflict(client):
    client.get_recipes_list.return_value = RecipeList.model_validate(
        RECIPES + [{**RECIPES[0], "_id": "t-beer-2"}]
    )
    with pytest.raises(Exception) as caught:
        await templates.find_template(client, "Beer Template")
    problem = caught.value.problems[0]
    assert problem.code == "CONFLICT" and "t-beer, t-beer-2" in problem.expected


def test_default_template_setting(monkeypatch):
    monkeypatch.delenv(templates.DEFAULT_TEMPLATE_SETTING, raising=False)
    assert templates.default_template_name() == "Beer Template"
    monkeypatch.setenv(templates.DEFAULT_TEMPLATE_SETTING, "Lager Template")
    assert templates.default_template_name() == "Lager Template"


# --- what is copied ---

@pytest.mark.asyncio
async def test_template_fields_leave_out_what_brewfather_sets(client):
    fields = await templates.template_fields(client, templates.Template("t-beer", "Beer Template", None))
    assert not [key for key in fields if key.startswith("_")]
    for key in ("name", "og", "ibu", "color", "nutrition", "styleOg", "data", "primaryTemp",
                "public", "createdAt"):
        assert key not in fields
    assert fields["equipment"] == BEER_TEMPLATE["equipment"]  # every field, also undeclared ones
    for key in ("water", "mash", "fermentation", "fgFormula", "defaults", "folderRefs"):
        assert fields[key] == BEER_TEMPLATE[key]
    assert fields["searchTags"] == ["house"]  # a copy is not a template


# --- create_recipe ---

@pytest.mark.asyncio
async def test_create_from_default_template(client):
    result = await create_recipe(
        name="Summer IPA", fields={"batchSize": 20, "notes": "n", "type": "All Grain"}
    )
    body = client.create_recipe.call_args.args[0]
    assert body["name"] == "Summer IPA"
    assert body["batchSize"] == 20 and body["notes"] == "n"  # the caller wins
    assert body["equipment"] == BEER_TEMPLATE["equipment"] and body["boilTime"] == 60
    assert "og" not in body and "_id" not in body
    assert result.splitlines() == [
        "Created recipe 'Summer IPA' with ID new1.",
        "From template 'Beer Template' (ID t-beer): equipment 'DevHops Grainfather G30', "
        "water 'Lauretana Naturale', mash 'High fermentability', fermentation 'Ale', "
        "and all other settings.",
        "Your fields replaced the template values of: batchSize.",
        "Note: batchSize 20 L differs from the equipment batchSize 15 L "
        "('DevHops Grainfather G30').",
    ]


@pytest.mark.asyncio
async def test_default_template_from_setting(client, monkeypatch):
    monkeypatch.setenv(templates.DEFAULT_TEMPLATE_SETTING, "hop water template")
    await create_recipe(name="Hop Water 1")
    client.get_recipe_data.assert_called_once_with("t-water")


@pytest.mark.asyncio
async def test_create_from_named_template(client):
    await create_recipe(name="Hop Water 1", template="Hop Water Template")
    client.get_recipe_data.assert_called_once_with("t-water")


@pytest.mark.asyncio
async def test_caller_object_replaces_template_object(client):
    result = await create_recipe(name="R", fields={"equipment": {"name": "Other kit"}})
    body = client.create_recipe.call_args.args[0]
    assert body["equipment"] == {"name": "Other kit"}
    assert "equipment 'DevHops" not in result and "replaced the template values of: equipment" in result


@pytest.mark.asyncio
async def test_create_without_template(client):
    result = await create_recipe(name="Plain", fields={"batchSize": 20}, template=None)
    client.get_recipes_list.assert_not_called()
    client.create_recipe.assert_called_once_with({"name": "Plain", "batchSize": 20})
    assert "No template" in result


@pytest.mark.asyncio
async def test_unknown_template_and_bad_field_reported_together(client):
    with pytest.raises(ToolError) as caught:
        await create_recipe(name="R", fields={"og": 1.05}, template="Lager Template")
    assert error_codes(str(caught.value)) == ["UNKNOWN_FIELD", "NOT_FOUND"]
    client.create_recipe.assert_not_called()


@pytest.mark.asyncio
async def test_template_ingredients_are_checked_against_inventory(client):
    stale = {**BEER_TEMPLATE, "hops": [{"_id": "gone", "name": "Citra", "amount": 10}]}
    client.get_recipe_data.return_value = stale
    client.get_inventory_list.return_value = AsyncMock(root=[])
    with pytest.raises(ToolError) as caught:
        await create_recipe(name="R")
    assert error_codes(str(caught.value)) == ["INVENTORY_ITEM_NOT_FOUND"]
    client.create_recipe.assert_not_called()


def test_equipment_notes_only_for_numbers_that_differ():
    body = {"batchSize": 15, "boilTime": 90, "efficiency": "x",
            "equipment": {"name": "G30", "batchSize": 15, "boilTime": 60, "efficiency": 72}}
    assert templates.equipment_notes(body) == [
        "Note: boilTime 90 min differs from the equipment boilTime 60 min ('G30')."
    ]
    assert templates.equipment_notes({"batchSize": 20}) == []


def test_describe_copy_without_named_settings():
    text = templates.describe_copy(templates.Template("t", "T", None), {"batchSize": 15}, {})
    assert text == "From template 'T' (ID t): all settings."


# --- list_recipe_templates ---

@pytest.mark.asyncio
async def test_list_recipe_templates_marks_default(client):
    assert await list_recipe_templates() == (
        "Name | ID | equipment | default\n"
        "Beer Template | t-beer | DevHops Grainfather G30 | yes\n"
        "Hop Water Template | t-water | Hop Water Equipment | "
    )


@pytest.mark.asyncio
async def test_list_recipe_templates_when_none(client):
    client.get_recipes_list.return_value = RecipeList.model_validate(RECIPES[2:])
    assert "No recipe has the tag 'template'" in await list_recipe_templates()
