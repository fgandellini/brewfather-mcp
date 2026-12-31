# type: ignore

import re

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from unittest.mock import patch, MagicMock, AsyncMock

from brewfather_mcp.server import (
    inventory_categories,
    read_fermentable_detail,
    read_hops_detail,
    read_yeasts_detail,
    inventory_summary,
    styles_based_inventory_prompt,
    read_batches_list,
    read_batch_detail,
    update_batch,
    read_recipes_list,
    read_recipe_detail,
    read_misc_detail,
    set_inventory,
    create_inventory_item,
    update_inventory_item,
    find_batches,
    find_recipes,
    list_inventory,
    create_recipe,
    update_recipe,
)
from brewfather_mcp.api import BrewfatherClient
from brewfather_mcp.types import (
    Batch,
    BatchList,
    FermentableList,
    HopList,
    InventoryCategory,
    Misc,
    MiscList,
    Recipe,
    RecipeList,
    YeastList,
)
from datetime import datetime, timezone


async def tool_error(call) -> str:
    """Await a tool call that must fail; return the error text."""
    with pytest.raises(ToolError) as caught:
        await call
    return str(caught.value)


def error_codes(text: str) -> list[str]:
    return re.findall(r"^ERROR ([A-Z_]+)$", text, re.M)


@pytest.fixture
def mock_brewfather_client(mocker):
    mocker.patch("os.getenv", "credential")
    client = AsyncMock(spec=BrewfatherClient)

    fermentable = MagicMock(
        name="Test Malt",
        type="Grain",
        supplier="Test Supplier",
        inventory=5.0,
        origin="Test Country",
        grain_category="Base",
        potential=1.037,
        potential_percentage=80.0,
        color=3.5,
        moisture=4.0,
        protein=11.0,
        diastatic_power=70,
        friability=80,
        not_fermentable=False,
        max_in_batch=100,
        coarse_fine_diff=1.0,
        fgdb=80,
        hidden=False,
        notes="Test notes",
        user_notes="",
        used_in="",
        substitutes="",
        cost_per_amount=None,
        best_before_date=None,
        manufacturing_date=None,
        fan=None,
        cgdb=None,
        acid=None,
        id="test-id",
    )

    hop = MagicMock(
        name="Test Hop",
        type="Pellet",
        origin="US",
        use="Boil",
        usage="Both",
        alpha=5.5,
        beta=None,
        inventory=100,
        time=60,
        ibu=0,
        oil=None,
        myrcene=None,
        caryophyllene=None,
        humulene=None,
        cohumulone=None,
        farnesene=None,
        hsi=None,
        year=None,
        temp=None,
        amount=None,
        substitutes="",
        used_in="",
        notes="",
        user_notes="",
        hidden=False,
        best_before_date=None,
        manufacturing_date=None,
        version="2.11.6",
        id="test-hop-id",
    )

    yeast = MagicMock(
        name="Test Yeast",
        type="Ale",
        form="Dry",
        laboratory="Test Lab",
        product_id="TY-01",
        inventory=2,
        amount=1,
        unit="pkg",
        attenuation=75,
        min_attenuation=None,
        max_attenuation=None,
        flocculation="Medium",
        min_temp=18,
        max_temp=24,
        max_abv=None,
        cells_per_pkg=None,
        age_rate=None,
        ferments_all=False,
        description="Test yeast description",
        user_notes="",
        hidden=False,
        best_before_date=None,
        manufacturing_date=None,
        timestamp=MagicMock(seconds=1613000000),
        created=MagicMock(seconds=1612000000),
        version="2.10.5",
        id="test-yeast-id",
        rev="abc123",
    )

    # Detail tools show the whole API response, which the client keeps in api_data
    fermentable.api_data = {"name": "Test Malt", "supplier": "Test Supplier", "origin": "Test Country"}
    hop.api_data = {"name": "Test Hop", "type": "Pellet", "origin": "US"}
    yeast.api_data = {"name": "Test Yeast", "laboratory": "Test Lab", "flocculation": "Medium"}

    fermentables_list = MagicMock(spec=FermentableList)
    fermentables_list.root = [fermentable]
    client.get_fermentables_list.return_value = fermentables_list
    client.get_fermentable_detail.return_value = fermentable

    hops_list = MagicMock(spec=HopList)
    hops_list.root = [hop]
    client.get_hops_list.return_value = hops_list
    client.get_hop_detail.return_value = hop

    yeasts_list = MagicMock(spec=YeastList)
    yeasts_list.root = [yeast]
    client.get_yeasts_list.return_value = yeasts_list
    client.get_yeast_detail.return_value = yeast

    # Mock Batch data - remove spec to avoid attribute restrictions
    mock_recipe = MagicMock()
    mock_recipe.name = "Test Recipe"
    mock_recipe.created = None
    mock_recipe.timestamp = None
    
    batch = MagicMock()
    batch.id = "test-batch-id"
    batch.name = "Test Batch"
    batch.batch_no = 1
    batch.status = "Fermenting"
    batch.brewer = "Test Brewer"
    batch.brew_date = int(datetime.now().timestamp() * 1000) # milliseconds
    batch.recipe = mock_recipe
    batch.recipe_id = "test-recipe-id"
    batch.brewed = True
    batch.fermentation_start_date = None
    batch.fermentation_end_date = None
    batch.bottling_date = None
    batch.og = None
    batch.fg = None
    batch.abv = None
    batch.carbonation_type = None
    batch.carbonation_level = None
    batch.notes = []
    batch.tags = []
    batch.measurements = []
    batch.measurement_devices = []
    # Add measured values that might be used in calculations
    batch.measured_og = None
    batch.measured_fg = None
    batch.measured_abv = None
    batch.estimated_og = 1.048
    batch.estimated_fg = 1.010
    batch.estimated_ibu = 30.2
    batch.measured_mash_ph = None
    batch.measured_first_wort_gravity = None
    batch.measured_pre_boil_gravity = None
    batch.measured_post_boil_gravity = None
    batch.measured_batch_size = None
    batch.measured_boil_size = None
    batch.measured_kettle_size = None
    batch.measured_fermenter_top_up = None
    batch.measured_bottling_size = None
    batch.measured_attenuation = None
    batch.measured_efficiency = None
    batch.measured_mash_efficiency = None
    batch.measured_kettle_efficiency = None
    batch.measured_conversion_efficiency = None
    batches_list = MagicMock(spec=BatchList)
    batches_list.root = [batch]
    client.get_batches_list.return_value = batches_list
    client.get_batch_detail.return_value = batch
    client.update_batch_detail.return_value = None # Typically PATCH doesn't return content

    # Mock Recipe data - remove spec to avoid attribute restrictions
    mock_style = MagicMock()
    mock_style.name = "Test Style"
    mock_style.category = "1"
    mock_style.type = "A"
    mock_style.style_guide = "BJCP 2021"
    
    mock_created = MagicMock()
    mock_created.to_datetime.return_value = datetime(2023, 1, 1, 10, tzinfo=timezone.utc)
    
    mock_timestamp = MagicMock()
    mock_timestamp.to_datetime.return_value = datetime(2023, 1, 1, 11, tzinfo=timezone.utc)
    
    recipe = MagicMock()
    recipe.id = "test-recipe-id"
    recipe.name = "Test Recipe"
    recipe.author = "Test Author"
    recipe.style = mock_style
    recipe.type = "All Grain"
    recipe.created = mock_created
    recipe.timestamp = mock_timestamp
    recipe.public = False
    recipe.tags = ["IPA", "hoppy"]
    recipe.style_conformity = True
    recipe.batch_size = 20.0
    recipe.boil_size = 25.0
    recipe.boil_time = 60
    recipe.efficiency = 75.0
    recipe.mash_efficiency = 80.0
    recipe.og = 1.050
    recipe.og_plato = 12.4
    recipe.fg = 1.010
    recipe.ibu = 40
    recipe.ibu_formula = "Tinseth"
    recipe.color = 6.0
    recipe.abv = 5.2
    recipe.attenuation = 80.0
    recipe.bu_gu_ratio = 0.8
    recipe.carbonation = 2.4
    recipe.pre_boil_gravity = 1.040
    recipe.fermentables = []
    recipe.hops = []
    recipe.yeasts = []
    recipe.miscs = []
    recipe.notes = "Test recipe notes"
    recipe.hidden = False
    recipes_list = MagicMock(spec=RecipeList)
    recipes_list.root = [recipe]
    client.get_recipes_list.return_value = recipes_list
    client.get_recipe_detail.return_value = recipe

    # Mock Miscellaneous data - remove spec to avoid attribute restrictions
    misc_item = MagicMock()
    misc_item.id = "test-misc-id"
    misc_item.name = "Test Misc Item"
    misc_item.type = "Fining"
    misc_item.inventory = 10.0
    misc_item.notes = "Test notes for misc"
    misc_item.api_data = {"name": "Test Misc Item", "notes": "Test notes for misc"}
    miscs_list = MagicMock(spec=MiscList)
    miscs_list.root = [misc_item]
    client.get_miscs_list.return_value = miscs_list
    client.get_misc_detail.return_value = misc_item

    # Mock inventory update methods
    client.update_inventory.return_value = None
    client.get_inventory_list.return_value = MagicMock(root=[])
    client.get_inventory_detail.return_value = hop

    return client


@pytest.fixture
def mock_mcp_context():
    context = AsyncMock()
    context.info = AsyncMock()
    context.report_progress = AsyncMock()
    return context


class TestBrewfatherMCP:
    @pytest.mark.asyncio
    async def test_inventory_categories(self):
        result = await inventory_categories()
        for kind in ("fermentables", "hops", "miscs", "yeasts"):
            assert f"\n{kind} | " in result

    @pytest.mark.asyncio
    async def test_read_fermentable_detail(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_fermentable_detail("test-id")
            assert "Test Malt" in result
            assert "Test Supplier" in result
            assert "Test Country" in result

    @pytest.mark.asyncio
    async def test_read_hops_detail(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_hops_detail("test-hop-id")
            assert "Test Hop" in result
            assert "Pellet" in result
            assert "US" in result

    @pytest.mark.asyncio
    async def test_read_yeasts_detail(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_yeasts_detail("test-yeast-id")
            assert "Test Yeast" in result
            assert "Test Lab" in result
            assert "Medium" in result

    @pytest.mark.asyncio
    async def test_inventory_summary(self, mock_brewfather_client, mock_mcp_context):
        with (
            patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client),
            patch(
                "brewfather_mcp.server.mcp.get_context", return_value=mock_mcp_context
            ),
            patch(
                "brewfather_mcp.inventory.get_fermentables_summary",
                return_value=[{"Name": "Test Malt", "Inventory": "5.0 kg"}],
            ),
            patch(
                "brewfather_mcp.inventory.get_hops_summary",
                return_value=[{"Name": "Test Hop", "Inventory": "100 g"}],
            ),
            patch(
                "brewfather_mcp.inventory.get_yeast_summary",
                return_value=[{"Name": "Test Yeast", "Inventory": "2 pkg"}],
            ),
        ):
            result = await inventory_summary()
            assert "Fermentables:" in result
            assert "Hops:" in result
            assert "Yeasts:" in result
            assert "Test Malt" in result
            assert "Test Hop" in result
            assert "Test Yeast" in result
            mock_mcp_context.report_progress.assert_called_with(100, 100)

    @pytest.mark.asyncio
    async def test_styles_based_inventory_prompt(self):
        messages = await styles_based_inventory_prompt()
        assert len(messages) == 2
        assert messages[0].role == "assistant"
        assert messages[1].role == "user"
        assert "BJCP" in messages[1].content.text

    # --- Batch Endpoint Tests ---
    @pytest.mark.asyncio
    async def test_read_batches_list_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_batches_list()
            mock_brewfather_client.get_batches_list.assert_called_once()
            assert "Name: Test Batch" in result
            assert "Batch Number: 1" in result
            assert "Status: Fermenting" in result

    @pytest.mark.asyncio
    async def test_read_batch_detail_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_batch_detail("test-batch-id")
            mock_brewfather_client.get_batch_detail.assert_called_once_with("test-batch-id")
            assert "Name: Test Batch" in result
            assert "Recipe Name: Test Recipe" in result

    @pytest.mark.asyncio
    async def test_update_batch_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            update_payload = {"status": "Completed"}
            result = await update_batch(batch_id="test-batch-id", status="Completed")
            mock_brewfather_client.update_batch_detail.assert_called_once_with("test-batch-id", update_payload)
            assert result == "Batch test-batch-id updated successfully."

    @pytest.mark.asyncio
    async def test_update_batch_no_params(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(update_batch(batch_id="test-batch-id"))
            mock_brewfather_client.update_batch_detail.assert_not_called()
            assert error_codes(result) == ["MISSING_FIELD"]

    @pytest.mark.asyncio
    async def test_update_batch_clear_fields(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await update_batch(batch_id="b", clear_fields=["measuredFg"])
            mock_brewfather_client.update_batch_detail.assert_called_once_with(
                "b", {"measuredFg": None}
            )
            assert result == "Batch b updated successfully."

    @pytest.mark.asyncio
    async def test_update_batch_invalid_value(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(update_batch(batch_id="b", measuredOg=2.0))
            mock_brewfather_client.update_batch_detail.assert_not_called()
            assert error_codes(result) == ["OUT_OF_RANGE"] and "field: measuredOg" in result

    @pytest.mark.asyncio
    async def test_update_batch_fg_above_stored_og(self, mock_brewfather_client):
        mock_brewfather_client.get_batch_detail.return_value.measured_og = 1.050
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(update_batch(batch_id="b", measuredFg=1.060))
            mock_brewfather_client.update_batch_detail.assert_not_called()
            assert error_codes(result) == ["OUT_OF_RANGE"] and "1.05" in result

    # --- Recipe Endpoint Tests ---
    @pytest.mark.asyncio
    async def test_read_recipes_list_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_recipes_list()
            mock_brewfather_client.get_recipes_list.assert_called_once()
            assert "Name: Test Recipe" in result
            assert "Author: Test Author" in result

    @pytest.mark.asyncio
    async def test_read_recipe_detail_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_recipe_detail("test-recipe-id")
            mock_brewfather_client.get_recipe_detail.assert_called_once_with("test-recipe-id")
            assert "Recipe: Test Recipe" in result
            assert "Name: Test Style" in result

    # --- Miscellaneous Inventory Endpoint Tests ---
    @pytest.mark.asyncio
    async def test_read_misc_detail_success(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await read_misc_detail("test-misc-id")
            mock_brewfather_client.get_misc_detail.assert_called_once_with("test-misc-id")
            assert "name: Test Misc Item" in result
            assert "notes: Test notes for misc" in result

    # --- Inventory Update Tool Tests ---
    # --- set_inventory ---

    @pytest.mark.asyncio
    async def test_set_inventory_amount(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await set_inventory(kind="hops", item_id="h1", amount=50.0)
            mock_brewfather_client.update_inventory.assert_called_once_with(
                InventoryCategory.HOPS, "h1", {"inventory": 50.0}
            )
            assert "h1" in result and "50.0" in result

    @pytest.mark.asyncio
    async def test_set_inventory_adjust(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await set_inventory(kind="hops", item_id="h1", adjust=-20.0)
            mock_brewfather_client.update_inventory.assert_called_once_with(
                InventoryCategory.HOPS, "h1", {"inventory_adjust": -20.0}
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "kwargs, code",
        [
            ({"kind": "hops", "item_id": "h1", "amount": 1.0, "adjust": 1.0}, "CONFLICT"),
            ({"kind": "hops", "item_id": "h1"}, "MISSING_FIELD"),
            ({"kind": "grains", "item_id": "h1", "amount": 1.0}, "INVALID_FIELD"),
            ({"kind": "hops", "item_id": "h1", "adjust": float("nan")}, "INVALID_FIELD"),
            ({"kind": "hops", "item_id": "h1", "amount": -1.0}, "OUT_OF_RANGE"),
            ({"kind": "hops", "item_id": "h1", "adjust": -101.0}, "OUT_OF_RANGE"),
        ],
    )
    async def test_set_inventory_invalid(self, mock_brewfather_client, kwargs, code):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(set_inventory(**kwargs))
            mock_brewfather_client.update_inventory.assert_not_called()
            assert error_codes(result) == [code]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kwargs", [{"amount": -5.0}, {"adjust": -500.0}])
    async def test_set_inventory_allow_negative(self, mock_brewfather_client, kwargs):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await set_inventory(kind="hops", item_id="h1", allow_negative=True, **kwargs)
            mock_brewfather_client.update_inventory.assert_called_once()
            mock_brewfather_client.get_inventory_detail.assert_not_called()

    # --- create / update inventory items ---

    @pytest.mark.asyncio
    async def test_create_inventory_item(self, mock_brewfather_client):
        mock_brewfather_client.create_inventory_item.return_value = '{"id": "new1"}'
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await create_inventory_item(
                kind="hops", name="Citra", fields={"alpha": 12.0}, amount=100.0
            )
            mock_brewfather_client.create_inventory_item.assert_called_once_with(
                InventoryCategory.HOPS,
                {"name": "Citra", "alpha": 12.0, "inventory": 100.0},
            )
            assert "with ID new1" in result

    @pytest.mark.asyncio
    async def test_create_misc_with_use(self, mock_brewfather_client):
        mock_brewfather_client.create_inventory_item.return_value = '{"id": "new1"}'
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await create_inventory_item(kind="miscs", name="Gelatin", fields={"use": "Primary"})
            mock_brewfather_client.create_inventory_item.assert_called_once_with(
                InventoryCategory.MISCS, {"name": "Gelatin", "use": "Primary"}
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "kwargs, codes",
        [
            ({"kind": "hops", "name": "Citra", "fields": {"alphaa": 1}}, ["UNKNOWN_FIELD"]),
            ({"kind": "grains", "name": "Citra"}, ["INVALID_FIELD"]),
            ({"kind": "hops", "name": ""}, ["INVALID_FIELD"]),
            ({"kind": "hops", "name": "Citra", "fields": {"inventory": 5}}, ["CONFLICT"]),
            ({"kind": "hops", "name": "Citra", "fields": {"name": "Other"}}, ["CONFLICT"]),
            ({"kind": "hops", "name": "Citra", "amount": float("nan")}, ["INVALID_FIELD"]),
            ({"kind": "hops", "name": "Citra", "amount": -1.0}, ["OUT_OF_RANGE"]),
            ({"kind": "miscs", "name": "Gelatin", "fields": {"type": "Fining"}}, ["MISSING_FIELD"]),
            ({"kind": "miscs", "name": "Gelatin"}, ["MISSING_FIELD"]),
            ({"kind": "miscs", "name": "Gelatin", "fields": {"use": "Primry"}}, ["INVALID_FIELD"]),
            ({"kind": "miscs", "name": "Gelatin", "fields": {"usee": "Boil"}}, ["UNKNOWN_FIELD", "MISSING_FIELD"]),
            (
                {"kind": "hops", "name": "Citra", "fields": {"name": "X", "type": "Powder"}, "amount": -1.0},
                ["CONFLICT", "INVALID_FIELD", "OUT_OF_RANGE"],
            ),
        ],
    )
    async def test_create_inventory_item_invalid(self, mock_brewfather_client, kwargs, codes):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(create_inventory_item(**kwargs))
            mock_brewfather_client.create_inventory_item.assert_not_called()
            assert error_codes(result) == codes

    @pytest.mark.asyncio
    async def test_create_inventory_item_duplicate_name(self, mock_brewfather_client):
        existing = MagicMock(id="h9")
        existing.name = "Citra"
        mock_brewfather_client.get_inventory_list.return_value = MagicMock(root=[existing])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(create_inventory_item(kind="hops", name="citra"))
            mock_brewfather_client.create_inventory_item.assert_not_called()
            assert error_codes(result) == ["DUPLICATE_ITEM"] and 'item_id=\"h9\"' in result

    @pytest.mark.asyncio
    async def test_update_inventory_item_rename_to_existing_name(self, mock_brewfather_client):
        existing = MagicMock(id="h9")
        existing.name = "Citra"
        mock_brewfather_client.get_inventory_list.return_value = MagicMock(root=[existing])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(
                update_inventory_item(kind="hops", item_id="h1", fields={"name": "Citra"})
            )
            assert error_codes(result) == ["DUPLICATE_ITEM"]
            await update_inventory_item(kind="hops", item_id="h9", fields={"name": "Citra"})
            mock_brewfather_client.update_inventory.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_inventory_item(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await update_inventory_item(
                kind="hops", item_id="h1", fields={"alpha": 11.5}
            )
            mock_brewfather_client.update_inventory.assert_called_once_with(
                InventoryCategory.HOPS, "h1", {"alpha": 11.5}
            )
            assert "h1" in result

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stock_field", ["inventory", "inventory_adjust"])
    async def test_update_inventory_item_rejects_stock_fields(
        self, mock_brewfather_client, stock_field
    ):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(
                update_inventory_item(kind="hops", item_id="h1", fields={stock_field: 5, "alpha": "x"})
            )
            mock_brewfather_client.update_inventory.assert_not_called()
            assert error_codes(result) == ["INVALID_FIELD", "INVALID_FIELD"]
            assert "set_inventory(" in result

    # --- search tools ---

    @staticmethod
    def _items(model_list, names, **attrs):
        items = []
        for index, name in enumerate(names):
            item = MagicMock()
            item.id = f"id{index}"
            item.name = name
            for key, value in attrs.items():
                setattr(item, key, value)
            items.append(item)
        model_list.root = items
        return model_list

    def _with_batches(self, client, names):
        batches = self._items(
            MagicMock(spec=BatchList), names,
            status="Fermenting", batch_no=1, brewer="me", brew_date=None, recipe_name="R",
            measured_og=1.050, measured_fg=None, measured_abv=None,
            estimated_og=1.048, estimated_fg=1.010, estimated_ibu=30.2,
        )
        client.get_batches_list.return_value = batches

    @pytest.mark.asyncio
    async def test_find_batches_by_name_case_insensitive(self, mock_brewfather_client):
        self._with_batches(mock_brewfather_client, ["IPA #1", "ipa #2", "Stout"])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await find_batches(name="IPA")
            assert "IPA #1" in result and "ipa #2" in result
            assert "OG 1.050 | FG 1.010 | IBU 30" in result
            params = mock_brewfather_client.get_batches_list.call_args.args[0]
            assert "measuredOg" in params.include
            assert "Stout" not in result

    @pytest.mark.asyncio
    async def test_find_batches_no_match(self, mock_brewfather_client):
        self._with_batches(mock_brewfather_client, ["Stout"])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            assert await find_batches(name="IPA") == "No batches found."

    @pytest.mark.asyncio
    async def test_find_batches_invalid_status(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(
                find_batches(status="Done", order_by_direction="up")
            )
            mock_brewfather_client.get_batches_list.assert_not_called()
            assert error_codes(result) == ["INVALID_FIELD", "INVALID_FIELD"]

    @pytest.mark.asyncio
    async def test_find_batches_status_sent(self, mock_brewfather_client):
        self._with_batches(mock_brewfather_client, ["Stout"])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await find_batches(status="Fermenting")
            params = mock_brewfather_client.get_batches_list.call_args.args[0]
            assert params.status == "Fermenting"

    @pytest.mark.asyncio
    async def test_find_recipes_by_name(self, mock_brewfather_client):
        recipes = self._items(
            MagicMock(spec=RecipeList), ["Pale Ale", "Porter"],
            author="me", style=None, type="All Grain",
            og=1.05, fg=1.01, ibu=35.4, abv=5.2, color=None,
        )
        mock_brewfather_client.get_recipes_list.return_value = recipes
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await find_recipes(name="pale")
            assert "Pale Ale" in result and "Porter" not in result
            assert "OG 1.050 | FG 1.010 | IBU 35 | ABV 5.2%" in result
            params = mock_brewfather_client.get_recipes_list.call_args.args[0]
            assert params.include == ["og", "fg", "ibu", "abv", "color"]
            assert await find_recipes(name="zzz") == "No recipes found."

    @pytest.mark.asyncio
    async def test_list_inventory_in_stock_only(self, mock_brewfather_client):
        mock_brewfather_client.get_inventory_list.return_value = self._items(
            MagicMock(spec=HopList), ["Citra"], inventory=100.0, type="Pellet", alpha=12.0, use="Boil"
        )
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await list_inventory(kind="hops")
            category, params = mock_brewfather_client.get_inventory_list.call_args.args
            assert category == InventoryCategory.HOPS
            assert params.inventory_exists is True and params.inventory_negative is None
            assert result.split("\n")[1].startswith("id0 | Citra | 100 | ")

    @pytest.mark.asyncio
    async def test_list_inventory_name_filter(self, mock_brewfather_client):
        mock_brewfather_client.get_inventory_list.return_value = self._items(
            MagicMock(spec=HopList), ["Citra", "Saaz"], inventory=1.0, type="Pellet", alpha=12.0, use="Boil"
        )
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await list_inventory(kind="hops", name="SAAZ")
            assert "Saaz" in result and "Citra" not in result
            assert await list_inventory(kind="hops", name="zzz") == (
                "No hops found in stock. (set in_stock_only=false to include items with no stock)"
            )
            assert await list_inventory(kind="hops", name="zzz", in_stock_only=False) == (
                "No hops found."
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stock", [{}, {"negative_only": True}])
    async def test_list_inventory_orders_locally_with_a_stock_filter(
        self, mock_brewfather_client, stock
    ):
        # With a stock filter the API orders only by stock, ascending
        mock_brewfather_client.get_inventory_list.return_value = HopList.model_validate([
            {"_id": "a", "name": "cascade", "inventory": 5, "alpha": None},
            {"_id": "b", "name": "Amarillo", "inventory": 9, "alpha": 9.2},
            {"_id": "c", "name": "Citra", "inventory": 1, "alpha": 12.1},
        ])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await list_inventory(kind="hops", order_by="name", **stock)
            params = mock_brewfather_client.get_inventory_list.call_args.args[1]
            assert params.order_by is None and params.order_by_direction is None
            assert [line.split(" | ")[1] for line in result.splitlines()[1:]] == [
                "Amarillo", "cascade", "Citra"
            ]
            result = await list_inventory(
                kind="hops", order_by="alpha", order_by_direction="desc", **stock
            )
            assert [line.split(" | ")[0] for line in result.splitlines()[1:]] == ["c", "b", "a"]
            result = await list_inventory(
                kind="hops", order_by="inventory", order_by_direction="desc", **stock
            )
            assert [line.split(" | ")[0] for line in result.splitlines()[1:]] == ["b", "a", "c"]

    @pytest.mark.asyncio
    async def test_list_inventory_api_orders_without_a_stock_filter(self, mock_brewfather_client):
        mock_brewfather_client.get_inventory_list.return_value = HopList.model_validate([])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await list_inventory(kind="hops", order_by="name", in_stock_only=False)
            params = mock_brewfather_client.get_inventory_list.call_args.args[1]
            assert params.order_by == "name"

    @pytest.mark.asyncio
    async def test_list_inventory_unknown_kind(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(list_inventory(kind="grains"))
            assert error_codes(result) == ["INVALID_FIELD"] and "field: kind" in result

    # --- recipe create / update ---

    @pytest.mark.asyncio
    async def test_create_recipe(self, mock_brewfather_client):
        mock_brewfather_client.create_recipe.return_value = '{"id": "r1"}'
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await create_recipe(name="Test", fields={"batchSize": 20.0}, template=None)
            mock_brewfather_client.create_recipe.assert_called_once_with(
                {"name": "Test", "batchSize": 20.0}
            )
            assert "with ID r1" in result

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "kwargs, codes",
        [
            ({"name": ""}, ["MISSING_FIELD"]),
            ({"name": "Test", "fields": {"og": 1.05}}, ["UNKNOWN_FIELD"]),
            ({"name": "Test", "fields": {"name": "Other"}}, ["CONFLICT"]),
        ],
    )
    async def test_create_recipe_invalid(self, mock_brewfather_client, kwargs, codes):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(create_recipe(**kwargs, template=None))
            mock_brewfather_client.create_recipe.assert_not_called()
            assert error_codes(result) == codes

    @pytest.mark.asyncio
    async def test_update_recipe(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await update_recipe(recipe_id="r1", fields={"notes": "hi"})
            mock_brewfather_client.update_recipe.assert_called_once_with(
                "r1", {"notes": "hi"}
            )
            assert "r1" in result

    @pytest.mark.asyncio
    async def test_update_recipe_invalid(self, mock_brewfather_client):
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(update_recipe(recipe_id="r1", fields={"hops": []}))
            mock_brewfather_client.update_recipe.assert_not_called()
            assert error_codes(result) == ["INVALID_FIELD"]

    @pytest.mark.asyncio
    async def test_recipe_ingredient_not_in_inventory(self, mock_brewfather_client):
        citra = MagicMock(id="h1")
        citra.name = "Citra"
        mock_brewfather_client.get_inventory_list.return_value = MagicMock(root=[citra])
        fields = {
            "batchSize": 0.1,
            "hops": [
                {"_id": "h1", "name": "Citra", "amount": 20},
                {"_id": "zz", "name": "Mosaic", "amount": 10},
                {"name": "Nelson", "amount": 5},
            ],
        }
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await tool_error(update_recipe(recipe_id="r1", fields=fields))
            mock_brewfather_client.update_recipe.assert_not_called()
            assert error_codes(result) == [
                "OUT_OF_RANGE", "INVENTORY_ITEM_NOT_FOUND", "INVENTORY_ITEM_NOT_FOUND"
            ]
            assert result.startswith("\n3 problems.")
            assert 'field: hops[1]._id (name "Mosaic")' in result

    @pytest.mark.asyncio
    async def test_recipe_with_inventory_ingredients_is_sent(self, mock_brewfather_client):
        citra = MagicMock(id="h1")
        citra.name = "Citra"
        mock_brewfather_client.get_inventory_list.return_value = MagicMock(root=[citra])
        hops = [{"_id": "h1", "name": "Citra", "amount": 20, "use": "Boil", "time": 60}]
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            await update_recipe(recipe_id="r1", fields={"hops": hops})
            mock_brewfather_client.update_recipe.assert_called_once_with("r1", {"hops": hops})

    @pytest.mark.asyncio
    async def test_search_tools_warn_when_results_may_be_truncated(
        self, mock_brewfather_client
    ):
        names = [f"Beer {i}" for i in range(500)]
        self._with_batches(mock_brewfather_client, names)
        mock_brewfather_client.get_inventory_list.return_value = self._items(
            MagicMock(spec=HopList), names, inventory=1.0, type="Pellet", alpha=12.0, use="Boil"
        )
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            for result in (
                await find_batches(name="Beer 1"),
                await find_batches(name="zzz"),
                await list_inventory(kind="hops", name="zzz"),
            ):
                assert "first 500" in result and "incomplete" in result

    @pytest.mark.asyncio
    async def test_search_tools_no_warning_for_small_accounts(
        self, mock_brewfather_client
    ):
        self._with_batches(mock_brewfather_client, ["Stout"])
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            assert "incomplete" not in await find_batches(name="Stout")

    @pytest.mark.asyncio
    async def test_create_tools_report_unparseable_response(self, mock_brewfather_client):
        mock_brewfather_client.create_recipe.return_value = "Created"
        with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
            result = await create_recipe(name="Test", template=None)
            assert "Created recipe 'Test'" in result and "Response: Created" in result


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["create_recipe", "update_recipe"])
async def test_recipe_tool_descriptions(tool_name):
    from brewfather_mcp.server import mcp

    tools = {tool.name: tool for tool in await mcp.list_tools()}
    description = tools[tool_name].description.lower()
    assert "metric" in description
    assert "replaces the whole list" in description
    assert "og" in description and "opened in the brewfather app" in description


# Values from a real batch: days are stored as midnight in Rome.
ROME_DAY_MS = 1792792800000  # 2026-10-24 00:00 Rome
STATUS_CHANGE_MS = 1784488729153  # 2026-07-19 21:18:49 Rome


@pytest.fixture
def rome_zone(monkeypatch):
    monkeypatch.delenv("BREWFATHER_MCP_TIMEZONE", raising=False)


@pytest.mark.asyncio
async def test_batch_detail_shows_days_and_local_times(mock_brewfather_client, rome_zone):
    from datetime import datetime, timezone

    batch = mock_brewfather_client.get_batch_detail.return_value
    batch.brew_date = ROME_DAY_MS
    batch.fermentation_start_date = datetime.fromtimestamp(ROME_DAY_MS / 1000, timezone.utc)
    batch.bottling_date = datetime.fromtimestamp(STATUS_CHANGE_MS / 1000, timezone.utc)
    batch.notes = [MagicMock(note="Fermenting", type="statusChanged", timestamp=STATUS_CHANGE_MS)]
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        result = await read_batch_detail("test-batch-id")
    assert "Brew Date: 2026-10-24\n" in result
    assert "Fermentation Start: 2026-10-24\n" in result
    assert "Bottling Date: 2026-07-19 21:18:49 CEST\n" in result
    assert "(2026-07-19 21:18:49 CEST)" in result


@pytest.mark.asyncio
async def test_batch_list_shows_brew_day(mock_brewfather_client, rome_zone):
    mock_brewfather_client.get_batches_list.return_value.root[0].brew_date = ROME_DAY_MS
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        result = await read_batches_list()
    assert "Brew Date: 2026-10-24\n" in result


@pytest.mark.asyncio
async def test_readings_show_local_times(mock_brewfather_client, rome_zone):
    from brewfather_mcp.server import (
        get_batch_last_reading,
        get_batch_readings_curve,
        get_batch_readings_summary,
    )

    reading = MagicMock(
        time=STATUS_CHANGE_MS, temp=18.0, sg=1.050, target_temp=None,
        battery=None, rssi=None, ph=None, pressure=None,
    )
    reading.name = "iSpindel"
    reading.api_data = {"time": STATUS_CHANGE_MS, "zzDeviceField": "x"}
    mock_brewfather_client.get_batch_last_reading.return_value = reading
    mock_brewfather_client.get_batch_readings.return_value = MagicMock(root=[reading])
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        last = await get_batch_last_reading("b")
        assert "Reading Time: 2026-07-19 21:18:49 CEST" in last
        assert "zzDeviceField: x" in last
        assert "2026-07-19 21:18 CEST |" in await get_batch_readings_summary("b")
        assert "2026-07-19 21:18 CEST |" in await get_batch_readings_curve("b")


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["list_batches", "find_batches", "get_batch_detail"])
async def test_batch_tool_descriptions_explain_days(tool_name):
    from brewfather_mcp.server import mcp

    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert "values with no time are days, not midnight" in tools[tool_name].description.lower()


@pytest.mark.asyncio
async def test_readings_curve_description_names_the_zone():
    from brewfather_mcp.server import mcp

    tools = {tool.name: tool for tool in await mcp.list_tools()}
    assert "same zone as the times" in tools["get_batch_readings_curve"].description


# --- error paths of read tools -------------------------------------------------------

from brewfather_mcp.errors import BrewfatherError, ErrorCode, Problem
from brewfather_mcp.server import get_batch_readings_curve, get_batch_readings_summary


@pytest.mark.asyncio
async def test_inventory_summary_names_the_kind_that_failed(mock_brewfather_client, mock_mcp_context):
    not_found = BrewfatherError(Problem(ErrorCode.API_ERROR, got="HTTP 503"))
    with (
        patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client),
        patch("brewfather_mcp.server.mcp.get_context", return_value=mock_mcp_context),
        patch("brewfather_mcp.server.get_fermentables_summary", return_value=[{"Name": "Malt"}]),
        patch("brewfather_mcp.server.get_hops_summary", side_effect=not_found),
        patch("brewfather_mcp.server.get_yeast_summary", side_effect=RuntimeError("boom")),
        patch("brewfather_mcp.server.get_miscs_summary", return_value=[]),
    ):
        result = await inventory_summary()
    assert "Name: Malt" in result
    assert "Hops: NOT AVAILABLE\nERROR API_ERROR" in result
    assert "Yeasts: NOT AVAILABLE\nERROR API_ERROR" in result and "RuntimeError: boom" in result


@pytest.mark.asyncio
async def test_inventory_summary_fails_when_every_kind_fails(mock_brewfather_client, mock_mcp_context):
    denied = BrewfatherError(Problem(ErrorCode.PERMISSION_DENIED))
    getters = ("get_fermentables_summary", "get_hops_summary", "get_yeast_summary", "get_miscs_summary")
    with (
        patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client),
        patch("brewfather_mcp.server.mcp.get_context", return_value=mock_mcp_context),
    ):
        for getter in getters:
            patch(f"brewfather_mcp.server.{getter}", side_effect=denied).start()
        try:
            result = await tool_error(inventory_summary())
        finally:
            patch.stopall()
    assert error_codes(result) == ["PERMISSION_DENIED"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs, codes",
    [
        ({"points": 0}, ["OUT_OF_RANGE"]),
        ({"since": "07/12/2026"}, ["INVALID_FIELD"]),
        ({"since": "2026-12-07", "until": "2026-12-01"}, ["CONFLICT"]),
        ({"points": 500, "until": "tomorrow"}, ["OUT_OF_RANGE", "INVALID_FIELD"]),
    ],
)
async def test_readings_curve_invalid(mock_brewfather_client, kwargs, codes):
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        result = await tool_error(get_batch_readings_curve(batch_id="b1", **kwargs))
    mock_brewfather_client.get_batch_readings.assert_not_called()
    assert error_codes(result) == codes


@pytest.mark.asyncio
async def test_readings_summary_limit(mock_brewfather_client):
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        result = await tool_error(get_batch_readings_summary(batch_id="b1", limit=0))
    assert error_codes(result) == ["OUT_OF_RANGE"] and "field: limit" in result


@pytest.mark.asyncio
async def test_misc_detail_shows_every_api_field(mock_brewfather_client, rome_zone):
    misc = mock_brewfather_client.get_misc_detail.return_value
    misc.api_data = {
        "name": "Test Misc Item", "use": "Mash", "time": 10, "timeIsDays": False,
        "concentration": None, "bestBeforeDate": ROME_DAY_MS, "zzFieldNoModelDeclares": "kept",
    }
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        result = await read_misc_detail("m1")
    for line in ("use: Mash", "time: 10\n", "timeIsDays: false", "concentration: null",
                 f"bestBeforeDate: {ROME_DAY_MS} (2026-10-24)", "zzFieldNoModelDeclares: kept"):
        assert line in result


@pytest.mark.asyncio
async def test_batch_detail_compares_mash_ph_with_water_target(mock_brewfather_client):
    batch = mock_brewfather_client.get_batch_detail.return_value
    batch.measured_mash_ph = 5.4
    batch.recipe.water.mash_ph = 5.3
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        assert "- Mash pH: 5.4 (+0.10)\n" in await read_batch_detail("b")
    batch.recipe.water = None
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        assert "- Mash pH: 5.4\n" in await read_batch_detail("b")


@pytest.mark.asyncio
async def test_recipe_and_batch_detail_end_with_every_api_field(mock_brewfather_client):
    mock_brewfather_client.get_recipe_detail.return_value.api_data = {"zzRecipeOnly": 1}
    mock_brewfather_client.get_batch_detail.return_value.api_data = {"zzBatchOnly": 2}
    with patch("brewfather_mcp.server.brewfather_client", mock_brewfather_client):
        assert "ALL API FIELDS\n--------------\nzzRecipeOnly: 1\n" in await read_recipe_detail("r")
        assert "ALL API FIELDS\n--------------\nzzBatchOnly: 2\n" in await read_batch_detail("b")

