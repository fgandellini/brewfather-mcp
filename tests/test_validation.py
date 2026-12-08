import pytest

from brewfather_mcp.errors import BrewfatherError, ErrorCode
from brewfather_mcp.readings import parse_day
from brewfather_mcp.types import InventoryCategory
from brewfather_mcp.validation import (
    ingredient_problems,
    parse_inventory_kind,
    require_number,
    validate_batch_update,
    validate_inventory_fields,
    validate_recipe_payload,
)

E = ErrorCode


def problems_of(call, *args, **kwargs) -> list[tuple[ErrorCode, str | None]]:
    """Run a validator that must fail; return (code, field) for each problem."""
    with pytest.raises(BrewfatherError) as caught:
        call(*args, **kwargs)
    return [(p.code, p.field) for p in caught.value.problems]


def only_problem(call, *args, **kwargs):
    with pytest.raises(BrewfatherError) as caught:
        call(*args, **kwargs)
    assert len(caught.value.problems) == 1, caught.value
    return caught.value.problems[0]


# --- numbers -------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, minimum, maximum, code, expected",
    [
        (True, None, None, E.INVALID_FIELD, "a number"),
        ("1.05", None, None, E.INVALID_FIELD, "a number"),
        (float("nan"), None, None, E.INVALID_FIELD, "a finite number"),
        (float("inf"), None, None, E.INVALID_FIELD, "a finite number"),
        (2.0, 0.1, 1.9, E.OUT_OF_RANGE, "a number from 0.1 to 1.9"),
        (-1, 0, None, E.OUT_OF_RANGE, "a number of at least 0"),
        (101, None, 100, E.OUT_OF_RANGE, "a number of at most 100"),
    ],
)
def test_require_number_rejects(value, minimum, maximum, code, expected):
    problem = only_problem(require_number, "x", value, minimum, maximum)
    assert (problem.code, problem.field, problem.expected) == (code, "x", expected)


def test_require_number_returns_float():
    assert require_number("x", 3, 0, 5) == 3.0


def test_parse_inventory_kind():
    assert parse_inventory_kind("hops") == InventoryCategory.HOPS
    problem = only_problem(parse_inventory_kind, "grains")
    assert (problem.code, problem.field, problem.got) == (E.INVALID_FIELD, "kind", "grains")
    assert "fermentables" in problem.expected


# --- batches -------------------------------------------------------------------


def test_batch_update_valid():
    values = {"measuredOg": 1.055, "status": "Fermenting"}
    assert validate_batch_update(values) == values


def test_batch_update_clear():
    assert validate_batch_update({}, ["measuredFg"]) == {"measuredFg": None}


@pytest.mark.parametrize(
    "values, expected",
    [
        ({"measuredOg": 2.0}, (E.OUT_OF_RANGE, "measuredOg")),
        ({"measuredOg": 0.05}, (E.OUT_OF_RANGE, "measuredOg")),
        ({"measuredMashPh": 14.5}, (E.OUT_OF_RANGE, "measuredMashPh")),
        ({"measuredBatchSize": -1}, (E.OUT_OF_RANGE, "measuredBatchSize")),
        ({"carbonationTemp": 101}, (E.OUT_OF_RANGE, "carbonationTemp")),
        ({"status": "Done"}, (E.INVALID_FIELD, "status")),
        ({"measuredOg": True}, (E.INVALID_FIELD, "measuredOg")),
        ({"measuredOg": float("nan")}, (E.INVALID_FIELD, "measuredOg")),
        ({"measuredOg": "1.05"}, (E.INVALID_FIELD, "measuredOg")),
        ({"colour": 1}, (E.UNKNOWN_FIELD, "colour")),
    ],
)
def test_batch_update_rejects(values, expected):
    assert problems_of(validate_batch_update, values) == [expected]


@pytest.mark.parametrize(
    "values, clear_fields, expected",
    [
        ({"measuredOg": 1.05}, ["measuredOg"], (E.CONFLICT, "measuredOg")),
        ({}, ["status"], (E.INVALID_FIELD, "clear_fields[0]")),
        ({}, ["measuredFg", "nope"], (E.UNKNOWN_FIELD, "clear_fields[1]")),
    ],
)
def test_batch_update_clear_conflicts(values, clear_fields, expected):
    assert problems_of(validate_batch_update, values, clear_fields) == [expected]


def test_batch_update_empty():
    assert problems_of(validate_batch_update, {}) == [(E.MISSING_FIELD, None)]


def test_batch_update_reports_every_problem():
    found = problems_of(
        validate_batch_update,
        {"measuredOg": 2.0, "status": "Done", "measuredFg": 1.01},
        ["measuredFg", "nope"],
    )
    assert found == [
        (E.OUT_OF_RANGE, "measuredOg"),
        (E.INVALID_FIELD, "status"),
        (E.CONFLICT, "measuredFg"),
        (E.UNKNOWN_FIELD, "clear_fields[1]"),
    ]


def test_unknown_field_suggests_close_match():
    problem = only_problem(validate_batch_update, {"measuredOG": 1.05})
    assert "'measuredOg'" in problem.fix


def test_unknown_field_without_close_match():
    problem = only_problem(validate_batch_update, {"zzz": 1})
    assert problem.fix == "remove 'zzz'"


# --- inventory items -------------------------------------------------------------


def test_inventory_valid_hop():
    fields = {"name": "Citra", "alpha": 12.0, "type": "Pellet"}
    assert validate_inventory_fields(InventoryCategory.HOPS, fields) == fields


def test_inventory_allows_null_to_clear():
    fields = {"supplier": None}
    assert validate_inventory_fields(InventoryCategory.FERMENTABLES, fields) == fields


@pytest.mark.parametrize(
    "category, fields, expected",
    [
        (InventoryCategory.HOPS, {"alphaa": 1}, (E.UNKNOWN_FIELD, "alphaa")),
        (InventoryCategory.HOPS, {"type": "Powder"}, (E.INVALID_FIELD, "type")),
        (InventoryCategory.HOPS, {"use": "Whirlpool"}, (E.INVALID_FIELD, "use")),
        (InventoryCategory.YEASTS, {"form": "Cube"}, (E.INVALID_FIELD, "form")),
        (InventoryCategory.YEASTS, {"flocculation": "Max"}, (E.INVALID_FIELD, "flocculation")),
        (InventoryCategory.FERMENTABLES, {"type": "Fruit"}, (E.INVALID_FIELD, "type")),
        (InventoryCategory.MISCS, {"type": "Metal"}, (E.INVALID_FIELD, "type")),
        (InventoryCategory.HOPS, {"_id": "x"}, (E.UNKNOWN_FIELD, "_id")),
        (InventoryCategory.HOPS, {"createdAt": "x"}, (E.UNKNOWN_FIELD, "createdAt")),
        (InventoryCategory.HOPS, {"inventory_adjust": 5}, (E.UNKNOWN_FIELD, "inventory_adjust")),
        (InventoryCategory.HOPS, {"alpha": float("nan")}, (E.INVALID_FIELD, "alpha")),
        (InventoryCategory.HOPS, {"alpha": True}, (E.INVALID_FIELD, "alpha")),
        (InventoryCategory.HOPS, {"alpha": "12"}, (E.INVALID_FIELD, "alpha")),
        (InventoryCategory.HOPS, {"hidden": "yes"}, (E.INVALID_FIELD, "hidden")),
        (InventoryCategory.HOPS, {"aroma": "fruity"}, (E.INVALID_FIELD, "aroma")),
        (InventoryCategory.HOPS, {"name": ""}, (E.INVALID_FIELD, "name")),
        (InventoryCategory.HOPS, {"origin": 5}, (E.INVALID_FIELD, "origin")),
        (InventoryCategory.HOPS, {}, (E.MISSING_FIELD, "fields")),
        (InventoryCategory.HOPS, {"type": ["Pellet"]}, (E.INVALID_FIELD, "type")),
    ],
)
def test_inventory_rejects(category, fields, expected):
    assert problems_of(validate_inventory_fields, category, fields) == [expected]


def test_inventory_reports_every_problem():
    found = problems_of(
        validate_inventory_fields,
        InventoryCategory.HOPS,
        {"alphaa": 1, "type": "Powder", "alpha": None},
    )
    assert found == [
        (E.UNKNOWN_FIELD, "alphaa"),
        (E.INVALID_FIELD, "type"),
        (E.INVALID_FIELD, "alpha"),
    ]


@pytest.mark.parametrize(
    "category, fields",
    [
        (InventoryCategory.HOPS, {"userNotes": "fresh", "cohumulone": 3.5, "usedIn": "IPA"}),
        (InventoryCategory.FERMENTABLES, {"friability": 80, "maxInBatch": 100}),
        (InventoryCategory.YEASTS, {"description": "clean", "fermentsAll": False}),
        (InventoryCategory.MISCS, {"useFor": "mash pH", "substitutes": ""}),
    ],
)
def test_inventory_accepts_undocumented_fields(category, fields):
    assert validate_inventory_fields(category, fields) == fields


def test_inventory_dates_become_local_midnight_milliseconds():
    body = validate_inventory_fields(
        InventoryCategory.HOPS, {"bestBeforeDate": "2027-03-31", "manufacturingDate": None}
    )
    assert body == {"bestBeforeDate": parse_day("2027-03-31"), "manufacturingDate": None}


@pytest.mark.parametrize("value", ["31/03/2027", 1798675200000, "2027-02-30"])
def test_inventory_rejects_bad_dates(value):
    problem = only_problem(
        validate_inventory_fields, InventoryCategory.YEASTS, {"bestBeforeDate": value}
    )
    assert problem.code == E.INVALID_FIELD and problem.expected == "a day as YYYY-MM-DD"


# --- null only for fields the API documents as nullable ---


@pytest.mark.parametrize(
    "category, field",
    [
        (InventoryCategory.HOPS, "type"),
        (InventoryCategory.HOPS, "alpha"),
        (InventoryCategory.HOPS, "use"),
        (InventoryCategory.FERMENTABLES, "type"),
        (InventoryCategory.FERMENTABLES, "color"),
        (InventoryCategory.YEASTS, "form"),
        (InventoryCategory.YEASTS, "unit"),
        (InventoryCategory.MISCS, "unit"),
        (InventoryCategory.MISCS, "use"),
    ],
)
def test_inventory_rejects_null_for_non_nullable_field(category, field):
    problem = only_problem(validate_inventory_fields, category, {field: None})
    assert (problem.code, problem.field) == (E.INVALID_FIELD, field)
    assert "cannot be cleared" in problem.expected


def test_null_text_field_fix_mentions_empty_string():
    problem = only_problem(validate_inventory_fields, InventoryCategory.HOPS, {"notes": None})
    assert "empty string" in problem.fix


@pytest.mark.parametrize(
    "category, field",
    [
        (InventoryCategory.HOPS, "beta"),
        (InventoryCategory.HOPS, "origin"),
        (InventoryCategory.FERMENTABLES, "supplier"),
        (InventoryCategory.FERMENTABLES, "grainCategory"),
        (InventoryCategory.YEASTS, "laboratory"),
        (InventoryCategory.YEASTS, "notes"),
        (InventoryCategory.MISCS, "concentration"),
    ],
)
def test_inventory_allows_null_for_nullable_field(category, field):
    assert validate_inventory_fields(category, {field: None}) == {field: None}


def test_grain_category_allowlist():
    fields = {"grainCategory": "Crystal/Caramel"}
    assert validate_inventory_fields(InventoryCategory.FERMENTABLES, fields) == fields
    assert problems_of(
        validate_inventory_fields, InventoryCategory.FERMENTABLES, {"grainCategory": "Toasted"}
    ) == [(E.INVALID_FIELD, "grainCategory")]


# --- recipes -------------------------------------------------------------------

HOP = {"_id": "h1", "name": "Citra", "amount": 20, "alpha": 12.0, "use": "Boil", "time": 60}


def test_recipe_create_minimal():
    assert validate_recipe_payload({"name": "Test"}, creating=True) == {"name": "Test"}


@pytest.mark.parametrize("data", [{}, {"name": ""}, {"name": "  "}, {"name": None}])
def test_recipe_create_requires_name(data):
    assert (E.MISSING_FIELD, "name") in problems_of(validate_recipe_payload, data, creating=True)


@pytest.mark.parametrize(
    "data, expected",
    [
        ({"_id": "x"}, (E.UNKNOWN_FIELD, "_id")),
        ({"data": {}}, (E.UNKNOWN_FIELD, "data")),
        ({"createdAt": "x"}, (E.UNKNOWN_FIELD, "createdAt")),
        ({"og": 1.05}, (E.UNKNOWN_FIELD, "og")),
        ({"ibu": 30}, (E.UNKNOWN_FIELD, "ibu")),
        ({"colour": 5}, (E.UNKNOWN_FIELD, "colour")),
        ({"type": "Brew in a Bag"}, (E.INVALID_FIELD, "type")),
        ({"batchSize": 0.1}, (E.OUT_OF_RANGE, "batchSize")),
        ({"efficiency": 20}, (E.OUT_OF_RANGE, "efficiency")),
        ({"mashEfficiency": 101}, (E.OUT_OF_RANGE, "mashEfficiency")),
        ({"batchSize": True}, (E.INVALID_FIELD, "batchSize")),
        ({"carbonationTemp": "cold"}, (E.INVALID_FIELD, "carbonationTemp")),
        ({"hops": "Citra"}, (E.INVALID_FIELD, "hops")),
        ({"hops": [HOP, "Citra"]}, (E.INVALID_FIELD, "hops[1]")),
        ({"ibuFormula": "magic"}, (E.INVALID_FIELD, "ibuFormula")),
        ({"type": {}}, (E.INVALID_FIELD, "type")),
        ({"ibuFormula": ["tinseth"]}, (E.INVALID_FIELD, "ibuFormula")),
        ({"style": "IPA"}, (E.INVALID_FIELD, "style")),
        ({"hidden": 1}, (E.INVALID_FIELD, "hidden")),
    ],
)
def test_recipe_rejects(data, expected):
    assert problems_of(validate_recipe_payload, {"name": "Test", **data}, creating=True) == [
        expected
    ]


def test_recipe_calculated_field_fix_says_why():
    problem = only_problem(validate_recipe_payload, {"og": 1.05}, creating=False)
    assert "calculates or manages" in problem.fix


def test_recipe_accepts_img_url():
    data = {"img_url": "https://example.com/x.png"}
    assert validate_recipe_payload(data, creating=False) == data


@pytest.mark.parametrize("field", ["fermentables", "hops", "miscs", "yeasts"])
@pytest.mark.parametrize("value", [[], None])
def test_recipe_update_refuses_erasing_an_ingredient_list(field, value):
    problem = only_problem(validate_recipe_payload, {field: value}, creating=False)
    assert (problem.code, problem.field) == (E.INVALID_FIELD, field)
    assert "replaces the whole list" in problem.expected


def test_recipe_update_accepts_full_ingredient_list():
    data = {"hops": [HOP]}
    assert validate_recipe_payload(data, creating=False) == data


def test_recipe_create_allows_empty_ingredient_array():
    data = {"name": "Test", "hops": []}
    assert validate_recipe_payload(data, creating=True) == data


def test_recipe_create_refuses_null_ingredient_list():
    assert problems_of(validate_recipe_payload, {"name": "T", "hops": None}, creating=True) == [
        (E.INVALID_FIELD, "hops")
    ]


def test_recipe_update_clear_author():
    assert validate_recipe_payload({"author": None}, creating=False) == {"author": None}


def test_recipe_update_name_cannot_be_cleared():
    assert problems_of(validate_recipe_payload, {"name": None}, creating=False) == [
        (E.INVALID_FIELD, "name")
    ]


def test_recipe_update_empty():
    assert problems_of(validate_recipe_payload, {}, creating=False) == [
        (E.MISSING_FIELD, "fields")
    ]


@pytest.mark.parametrize("name", ["", "   "])
def test_recipe_update_rejects_blank_name(name):
    assert problems_of(validate_recipe_payload, {"name": name}, creating=False) == [
        (E.INVALID_FIELD, "name")
    ]


@pytest.mark.parametrize("field", ["type", "batchSize", "efficiency", "boilTime", "notes"])
def test_recipe_rejects_null_for_non_optional_field(field):
    problem = only_problem(validate_recipe_payload, {field: None}, creating=False)
    assert (problem.code, problem.field) == (E.INVALID_FIELD, field)


@pytest.mark.parametrize("field", ["author", "style", "styleConformity"])
def test_recipe_allows_null_for_optional_field(field):
    assert validate_recipe_payload({field: None}, creating=False) == {field: None}


def test_recipe_allows_empty_string_to_clear_text():
    assert validate_recipe_payload({"notes": ""}, creating=False) == {"notes": ""}


def test_recipe_reports_every_problem():
    found = problems_of(
        validate_recipe_payload,
        {"og": 1.05, "batchSize": 0.1, "hops": [{**HOP, "alpha": 120}]},
        creating=True,
    )
    assert found == [
        (E.MISSING_FIELD, "name"),
        (E.UNKNOWN_FIELD, "og"),
        (E.OUT_OF_RANGE, "batchSize"),
        (E.OUT_OF_RANGE, "hops[0].alpha"),
    ]


# --- ingredient values (C3) --------------------------------------------------------


def test_ingredient_valid():
    assert ingredient_problems("hops", [HOP]) == []


def test_ingredient_ignores_unknown_and_null_keys():
    item = {**HOP, "actualTime": 60, "ibu": 30.5, "percentage": None, "type": None, "use": ""}
    assert ingredient_problems("hops", [item]) == []


@pytest.mark.parametrize(
    "kind, change, expected",
    [
        ("hops", {"name": ""}, (E.MISSING_FIELD, "hops[0].name")),
        ("hops", {"amount": None}, (E.MISSING_FIELD, "hops[0].amount")),
        ("hops", {"amount": 0}, (E.OUT_OF_RANGE, "hops[0].amount")),
        ("hops", {"amount": -5}, (E.OUT_OF_RANGE, "hops[0].amount")),
        ("hops", {"amount": "20g"}, (E.INVALID_FIELD, "hops[0].amount")),
        ("hops", {"alpha": 120}, (E.OUT_OF_RANGE, "hops[0].alpha")),
        ("hops", {"time": -1}, (E.OUT_OF_RANGE, "hops[0].time")),
        ("hops", {"use": "Whirlpool"}, (E.INVALID_FIELD, "hops[0].use")),
        ("hops", {"type": "Powder"}, (E.INVALID_FIELD, "hops[0].type")),
    ],
)
def test_ingredient_rejects(kind, change, expected):
    found = [(p.code, p.field) for p in ingredient_problems(kind, [{**HOP, **change}])]
    assert found == [expected]


def test_ingredient_missing_amount_names_the_unit():
    item = {"_id": "f1", "name": "Pale"}
    problem = ingredient_problems("fermentables", [item])[0]
    assert problem.field == "fermentables[0].amount" and "kg" in problem.expected


def test_ingredient_kind_specific_enums():
    yeast = {"_id": "y1", "name": "US-05", "amount": 1, "form": "Cube"}
    misc = {"_id": "m1", "name": "Gypsum", "amount": 2, "use": "Kettle", "unit": "g"}
    found = [(p.code, p.field) for p in ingredient_problems("yeasts", [yeast])]
    found += [(p.code, p.field) for p in ingredient_problems("miscs", [misc])]
    assert found == [(E.INVALID_FIELD, "yeasts[0].form"), (E.INVALID_FIELD, "miscs[0].use")]


def test_recipe_search_tags_are_texts():
    data = {"searchTags": ["IPA", "house"]}
    assert validate_recipe_payload(data, creating=False) == data
    for bad in ("IPA", ["IPA", 3], [{"name": "IPA"}]):
        assert problems_of(validate_recipe_payload, {"searchTags": bad}, creating=False) == [
            (E.INVALID_FIELD, "searchTags")
        ]
