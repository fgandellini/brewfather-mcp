from types import SimpleNamespace

import pytest

from brewfather_mcp.formatter import (
    _format_equipment,
    _format_hop,
    format_api_data,
    format_recipe_details,
)
from brewfather_mcp.types.base import EquipmentProfile
from brewfather_mcp.types.batch import BatchMisc
from brewfather_mcp.types.recipe import RecipeDetail

ROME_DAY_MS = 1792792800000  # 2026-10-24 00:00 Rome
STATUS_CHANGE_MS = 1784488729153  # 2026-07-19 21:18:49 Rome


@pytest.fixture(autouse=True)
def rome_zone(monkeypatch):
    monkeypatch.delenv("BREWFATHER_MCP_TIMEZONE", raising=False)


def test_api_data_shows_every_field_nested():
    text = format_api_data({
        "name": "Canary",
        "equipment": {"name": "G30", "boilSize": 17.58},
        "hops": [{"name": "Citra", "use": "Dry Hop"}, {"name": "Cascade"}],
        "tags": ["ipa", "hoppy"],
        "folderRefs": [],
        "defaults": {},
        "public": False,
        "firstWortGravity": None,
    })
    assert text == """ALL API FIELDS
--------------
name: Canary
equipment:
  name: G30
  boilSize: 17.58
hops:
  [0]:
    name: Citra
    use: Dry Hop
  [1]:
    name: Cascade
tags: ["ipa", "hoppy"]
folderRefs: []
defaults: {}
public: false
firstWortGravity: null
"""


def test_api_data_quotes_only_ambiguous_strings():
    text = format_api_data({"a": "", "b": "two\nlines", "c": " padded", "d": "plain text"})
    assert 'a: ""\n' in text
    assert 'b: "two\\nlines"\n' in text
    assert 'c: " padded"\n' in text
    assert "d: plain text\n" in text


def test_api_data_adds_local_times_by_field_name():
    text = format_api_data({
        "brewDate": ROME_DAY_MS,
        "bottlingDate": STATUS_CHANGE_MS,
        "notes": [{"timestamp": STATUS_CHANGE_MS}],
        "_created": {"_seconds": 1784488729, "_nanoseconds": 0},
        "time": 60,  # a hop boil time in minutes, not a time of day
        "cellsPerPkg": 200000000000,  # as large as an epoch, but a count
        "bestBeforeDate": None,
    })
    assert f"brewDate: {ROME_DAY_MS} (2026-10-24)\n" in text
    assert f"bottlingDate: {STATUS_CHANGE_MS} (2026-07-19 21:18:49 CEST)\n" in text
    assert f"timestamp: {STATUS_CHANGE_MS} (2026-07-19 21:18:49 CEST)\n" in text
    assert "_seconds: 1784488729 (2026-07-19 21:18:49 CEST)\n" in text
    assert "time: 60\n" in text
    assert "cellsPerPkg: 200000000000\n" in text
    assert "bestBeforeDate: null\n" in text


def test_equipment_shows_main_values_with_units():
    equipment = EquipmentProfile.model_validate({
        "name": "Grainfather G30", "boilSize": 17.58, "postBoilKettleVol": 14.583333,
        "boilTime": 60, "efficiency": 72, "efficiencyType": "Fermenter", "mashTunLoss": 0,
    })
    text = _format_equipment(equipment)
    assert text.startswith("Name: Grainfather G30\n")
    for line in ("Boil Size: 17.58 L\n", "Post-Boil Kettle Volume: 14.58 L\n", "Boil Time: 60 min\n",
                 "Brewhouse Efficiency: 72%\n", "Efficiency Type: Fermenter\n", "Mash Tun Loss: 0 L\n"):
        assert line in text
    assert "Fermenter Loss" not in text  # missing values are left out
    assert _format_equipment(None) == "Name: N/A\n"
    assert _format_equipment(EquipmentProfile()) == "Name: N/A\n"


def hop(**fields):
    values = dict(name="Citra", amount=20.0, alpha=12.0, use="Boil", time=None,
                  time_unit=None, day=None, temp=None)
    return SimpleNamespace(**(values | fields))


@pytest.mark.parametrize("fields, expected", [
    ({"time": 60}, "Citra: 20.0g (12.0% AA) - Boil for 60 min\n"),
    ({"use": "Dry Hop", "time": 3, "time_unit": "day", "day": 3},
     "Citra: 20.0g (12.0% AA) - Dry Hop for 3 days, added on fermentation day 3\n"),
    ({"use": "Dry Hop", "time": 4}, "Citra: 20.0g (12.0% AA) - Dry Hop for 4 days\n"),
    ({"use": "Aroma", "time": 20, "temp": 80}, "Citra: 20.0g (12.0% AA) - Aroma for 20 min @ 80°C\n"),
    ({}, "Citra: 20.0g (12.0% AA) - Boil\n"),
])
def test_hop_line(fields, expected):
    assert _format_hop(hop(**fields)) == expected


def test_batch_misc_without_use():
    # Brewfather copies a batch misc from its inventory item, which may have no use
    misc = BatchMisc.model_validate({"_id": "m1", "name": "Gelatin", "type": "Fining", "amount": 12})
    assert misc.use is None


@pytest.mark.parametrize(
    "fields, line",
    [
        ({"use": "Primary"}, "Gelatin: 12.0 g - Primary\n"),
        ({}, "Gelatin: 12.0 g\n"),
    ],
)
def test_recipe_misc_line(fields, line):
    recipe = RecipeDetail.model_validate({
        "_id": "r1", "name": "Canary",
        "miscs": [{"name": "Gelatin", "amount": 12, "unit": "g", **fields}],
    })
    assert line in format_recipe_details(recipe)
