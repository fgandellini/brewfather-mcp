import json
import os
import subprocess
import sys
import pytest
import httpx
from pathlib import Path
from respx import MockRouter
from typing import List, Tuple

from brewfather_mcp.errors import BrewfatherError, ErrorCode, UnreadableResponse, unexpected_error
from brewfather_mcp.api import (
    BrewfatherClient,
    BASE_URL,
    ListQueryParams,
    created_id,
)
from brewfather_mcp.types import (
    InventoryCategory,
    Batch,
    BatchDetail,
    BatchList,
    FermentableDetail,
    FermentableList,
    HopDetail,
    HopList,
    Misc,
    MiscList,
    Recipe,
    RecipeDetail,
    RecipeList,
    YeastDetail,
    YeastList,
)


@pytest.fixture
def client(monkeypatch) -> BrewfatherClient:
    """Create a BrewfatherClient instance with mock credentials."""
    monkeypatch.setenv("BREWFATHER_API_USER_ID", "testuser")
    monkeypatch.setenv("BREWFATHER_API_KEY", "testkey")
    return BrewfatherClient()


def load_debug_json(filename: str) -> dict | list:
    """Load JSON data from debug directory."""
    debug_path = Path(__file__).parent.parent / "debug" / filename
    with open(debug_path, "r") as f:
        return json.load(f)


def get_debug_files_by_type(pattern: str) -> List[Tuple[str, str]]:
    """Get all debug JSON files matching a regex pattern.
    
    Args:
        pattern: Regex pattern to match against filenames (without .json extension).
                 Use a capture group to extract the test_id part.
    
    Returns:
        List of tuples: (filename, test_id)
    """
    import re
    debug_dir = Path(__file__).parent.parent / "debug"
    files = []
    
    for json_file in debug_dir.glob("*.json"):
        # Skip files with query parameters in the name
        if "?" in json_file.name:
            continue
            
        filename = json_file.name
        stem = json_file.stem  # filename without .json
        
        match = re.match(pattern, stem)
        if match:
            # Extract test_id from first capture group, or use "list" as fallback
            test_id = match.group(1) if match.groups() and match.group(1) else "list"
            files.append((filename, test_id))
    
    return files


version_mock = {
    "_rev": "foo",
    "_version": "2.8.1",
    "_timestamp": {"_seconds": 1644033488, "_nanoseconds": 107000000},
    "_timestamp_ms": 1644033488107,
    "_created": {"_seconds": 1621674499, "_nanoseconds": 901000000},
}


async def _error_of(call) -> BrewfatherError:
    with pytest.raises(BrewfatherError) as caught:
        await call
    assert len(caught.value.problems) == 1
    return caught.value


@pytest.mark.asyncio
async def test_404_names_the_id_and_the_finder_tool(
    client: BrewfatherClient, respx_mock: MockRouter
):
    respx_mock.get(f"{BASE_URL}/recipes/r1").mock(return_value=httpx.Response(404, text="Not Found"))
    problem = (await _error_of(client.get_recipe_detail("r1"))).problems[0]
    assert problem.code == ErrorCode.NOT_FOUND
    assert problem.field == "recipe ID" and problem.got == "r1"
    assert "find_recipes" in problem.fix


@pytest.mark.asyncio
async def test_404_inventory_item(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.patch(f"{BASE_URL}/inventory/hops/h1").mock(return_value=httpx.Response(404))
    problem = (
        await _error_of(client.update_inventory(InventoryCategory.HOPS, "h1", {"alpha": 5.0}))
    ).problems[0]
    assert problem.field == "hops inventory item ID" and problem.got == "h1"
    assert 'list_inventory(kind="hops"' in problem.fix


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, method, expected_text",
    [
        ("batches/b1", "get_batch_detail", "find_batches"),
        ("batches/b1/readings/last", "get_batch_last_reading", "sensor reading"),
        ("batches/b1/readings", "get_batch_readings", "sensor reading"),
        ("batches/b1/brewtracker", "get_batch_brewtracker", "brew tracker"),
    ],
)
async def test_404_batch_paths(
    client: BrewfatherClient, respx_mock: MockRouter, path, method, expected_text
):
    respx_mock.get(f"{BASE_URL}/{path}").mock(return_value=httpx.Response(404))
    problem = (await _error_of(getattr(client, method)("b1"))).problems[0]
    assert problem.code == ErrorCode.NOT_FOUND and problem.got == "b1"
    assert expected_text in f"{problem.expected} {problem.fix}"


@pytest.mark.asyncio
async def test_400_shows_the_api_body(client: BrewfatherClient, respx_mock: MockRouter):
    errors = [{"field": "batchSize", "message": "must be a number"}]
    respx_mock.patch(f"{BASE_URL}/recipes/r1").mock(return_value=httpx.Response(400, json=errors))
    problem = (await _error_of(client.update_recipe("r1", {"batchSize": 20}))).problems[0]
    assert problem.code == ErrorCode.API_REJECTED
    assert problem.field == "PATCH /v2/recipes/r1"
    assert problem.got == errors


@pytest.mark.asyncio
async def test_422_text_body(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.post(f"{BASE_URL}/inventory/hops").mock(
        return_value=httpx.Response(422, text="Invalid inventory\n")
    )
    problem = (
        await _error_of(client.create_inventory_item(InventoryCategory.HOPS, {"name": "x"}))
    ).problems[0]
    assert problem.code == ErrorCode.API_REJECTED and problem.got == "Invalid inventory"


@pytest.mark.asyncio
async def test_401(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.patch(f"{BASE_URL}/batches/b1").mock(return_value=httpx.Response(401))
    error = await _error_of(client.update_batch_detail("b1", {"status": "Completed"}))
    assert error.codes == [ErrorCode.AUTH_FAILED]
    assert "credentials" in error.problems[0].fix


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, path, call, scope",
    [
        ("get", "recipes/r1", lambda c: c.get_recipe_detail("r1"), "recipes.read"),
        ("post", "recipes", lambda c: c.create_recipe({"name": "x"}), "recipes.write"),
        (
            "patch",
            "inventory/miscs/m1",
            lambda c: c.update_inventory(InventoryCategory.MISCS, "m1", {"inventory": 1}),
            "inventory.write",
        ),
        ("get", "batches/b1", lambda c: c.get_batch_detail("b1"), "batches.read"),
    ],
)
async def test_403_names_the_missing_scope(
    client: BrewfatherClient, respx_mock: MockRouter, method, path, call, scope
):
    getattr(respx_mock, method)(f"{BASE_URL}/{path}").mock(return_value=httpx.Response(403))
    problem = (await _error_of(call(client))).problems[0]
    assert problem.code == ErrorCode.PERMISSION_DENIED
    assert scope in problem.expected and scope in problem.fix


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers, expected_fix",
    [
        ({"Retry-After": "30"}, "wait 30 seconds"),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, "wait until Wed, 21 Oct 2026"),
        ({}, "wait a few minutes"),
    ],
)
async def test_429(client: BrewfatherClient, respx_mock: MockRouter, headers, expected_fix):
    respx_mock.get(f"{BASE_URL}/batches/b1").mock(return_value=httpx.Response(429, headers=headers))
    problem = (await _error_of(client.get_batch_detail("b1"))).problems[0]
    assert problem.code == ErrorCode.RATE_LIMITED
    assert "500 calls per hour" in problem.expected
    assert problem.fix.startswith(expected_fix)


@pytest.mark.asyncio
async def test_429_on_writes(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.post(f"{BASE_URL}/recipes").mock(return_value=httpx.Response(429))
    error = await _error_of(client._make_post_request(f"{BASE_URL}/recipes", {}))
    assert error.codes == [ErrorCode.RATE_LIMITED]


@pytest.mark.asyncio
async def test_5xx(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
        return_value=httpx.Response(503, text="Service Unavailable")
    )
    problem = (await _error_of(client.get_fermentables_list())).problems[0]
    assert problem.code == ErrorCode.API_ERROR
    assert problem.got == 'HTTP 503: "Service Unavailable"'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "category, body",
    [
        (InventoryCategory.HOPS, {"inventory_adjust": -20}),
        (InventoryCategory.FERMENTABLES, {"inventory": 25.5}),
        (InventoryCategory.MISCS, {"inventory": 3}),
        (InventoryCategory.YEASTS, {"inventory_adjust": 2}),
    ],
)
async def test_update_inventory_patch(
    client: BrewfatherClient,
    respx_mock: MockRouter,
    category: InventoryCategory,
    body: dict,
):
    respx_mock.patch(f"{BASE_URL}/inventory/{category}/item1").mock(
        return_value=httpx.Response(200)
    )
    await client.update_inventory(category, "item1", body)
    request = respx_mock.calls.last.request
    assert request.method == "PATCH"
    assert json.loads(request.content) == body


@pytest.mark.asyncio
async def test_create_inventory_item_post(
    client: BrewfatherClient, respx_mock: MockRouter
):
    data = {"name": "Citra", "alpha": 12.0, "inventory": 100}
    respx_mock.post(f"{BASE_URL}/inventory/hops").mock(
        return_value=httpx.Response(200, json={"id": "new1"})
    )
    result = await client.create_inventory_item(InventoryCategory.HOPS, data)
    request = respx_mock.calls.last.request
    assert request.method == "POST"
    assert json.loads(request.content) == data
    assert json.loads(result) == {"id": "new1"}


def test_query_params_include_and_order():
    params = ListQueryParams(
        include=["recipe.fermentables", "notes"], order_by="name", order_by_direction="desc"
    )
    query = params.as_query_param_str()
    assert "include=recipe.fermentables,notes" in query
    assert "order_by=name" in query
    assert "order_by_direction=desc" in query


def test_query_params_status():
    params = ListQueryParams(status="Fermenting")
    assert "status=Fermenting" in params.as_query_param_str()


@pytest.mark.asyncio
async def test_get_inventory_list_hops(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.get(f"{BASE_URL}/inventory/hops").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "_id": "h1",
                    "name": "Citra",
                    "alpha": 12.0,
                    "inventory": 100,
                    "type": "Pellet",
                    "use": "Boil",
                }
            ],
        )
    )
    result = await client.get_inventory_list(InventoryCategory.HOPS)
    assert isinstance(result, HopList)
    assert [item.id for item in result.root] == ["h1"]


@pytest.mark.asyncio
async def test_create_recipe_post(client: BrewfatherClient, respx_mock: MockRouter):
    data = {"name": "Test", "batchSize": 20.0}
    respx_mock.post(f"{BASE_URL}/recipes").mock(
        return_value=httpx.Response(200, json={"id": "r1"})
    )
    result = await client.create_recipe(data)
    request = respx_mock.calls.last.request
    assert request.method == "POST"
    assert json.loads(request.content) == data
    assert json.loads(result) == {"id": "r1"}


@pytest.mark.asyncio
async def test_update_recipe_patch(client: BrewfatherClient, respx_mock: MockRouter):
    data = {"notes": "hello"}
    respx_mock.patch(f"{BASE_URL}/recipes/r1").mock(return_value=httpx.Response(200))
    await client.update_recipe("r1", data)
    request = respx_mock.calls.last.request
    assert request.method == "PATCH"
    assert json.loads(request.content) == data


@pytest.mark.parametrize(
    "response, expected",
    [
        ('{"id": "abc"}', "abc"),
        ('{"_id": "abc"}', "abc"),
        ('{"other": 1}', None),
        ("not json", None),
        ("[1]", None),
    ],
)
def test_created_id(response, expected):
    assert created_id(response) == expected


class TestFermentables:
    @pytest.mark.asyncio
    async def test_get_fermentables_list(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_data = [
            {
                "_id": "f1",
                "name": "Pilsner Malt",
                "inventory": 10.0,
                "type": "Grain",
                "supplier": "Weyermann",
            }
        ]
        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_fermentables_list()
        assert isinstance(result, FermentableList)
        assert len(result.root) == 1
        assert result.root[0].id == "f1"
        assert result.root[0].name == "Pilsner Malt"

    @pytest.mark.asyncio
    async def test_get_fermentable_detail(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        item_id = "f1_detail"
        mock_data = {
            "_id": item_id,
            "name": "CaraPils",
            "inventory": 5.0,
            "potential": 1.035,
            "type": "Grain",
            "supplier": "Briess",
            "color": 2.0,
            "potentialPercentage": 80.0,
            "potential": 1.035,
        } | version_mock
        respx_mock.get(f"{BASE_URL}/inventory/fermentables/{item_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_fermentable_detail(item_id)
        assert isinstance(result, FermentableDetail)
        assert result.id == item_id
        assert result.potential == 1.035

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^inventory_fermentables(?:_(.+))?$"))
    @pytest.mark.asyncio
    async def test_fermentables_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all fermentables debug data validates correctly."""
        mock_data = load_debug_json(filename)
        
        if filename == "inventory_fermentables.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_fermentables_list()
            assert isinstance(result, FermentableList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            item_id = filename.replace("inventory_fermentables_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/inventory/fermentables/{item_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_fermentable_detail(item_id)
            assert isinstance(result, FermentableDetail)
            assert result.id == item_id


class TestHops:
    @pytest.mark.asyncio
    async def test_get_hops_list(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_data = [
            {
                "_id": "h1",
                "name": "Cascade",
                "inventory": 200.0,
                "alpha": 5.5,
                "type": "Pellet",
            }
        ]
        respx_mock.get(f"{BASE_URL}/inventory/hops").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_hops_list()
        assert isinstance(result, HopList)
        assert len(result.root) == 1
        assert result.root[0].name == "Cascade"

    @pytest.mark.asyncio
    async def test_get_hop_detail(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        item_id = "h1_detail"
        mock_data = {
            "_id": item_id,
            "name": "Citra",
            "inventory": 100.0,
            "alpha": 12.0,
            "type": "Pellet",
            "use": "Aroma",
        } | version_mock
        respx_mock.get(f"{BASE_URL}/inventory/hops/{item_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_hop_detail(item_id)
        assert isinstance(result, HopDetail)
        assert result.alpha == 12.0

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^inventory_hops(?:_(.+))?$"))
    @pytest.mark.asyncio
    async def test_hops_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all hops debug data validates correctly."""
        mock_data = load_debug_json(filename)
        
        if filename == "inventory_hops.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/inventory/hops").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_hops_list()
            assert isinstance(result, HopList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            item_id = filename.replace("inventory_hops_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/inventory/hops/{item_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_hop_detail(item_id)
            assert isinstance(result, HopDetail)
            assert result.id == item_id


class TestYeasts:
    @pytest.mark.asyncio
    async def test_get_yeasts_list(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_data = [
            {
                "_id": "y1",
                "name": "US-05",
                "inventory": 5.0,
                "attenuation": 81,
                "type": "Ale",
            }
        ]
        respx_mock.get(f"{BASE_URL}/inventory/yeasts").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_yeasts_list()
        assert isinstance(result, YeastList)
        assert len(result.root) == 1
        assert result.root[0].attenuation == 81

    @pytest.mark.asyncio
    async def test_get_yeast_detail(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        item_id = "y1_detail"
        mock_data = {
            "_id": item_id,
            "name": "WLP001",
            "inventory": 2.0,
            "attenuation": 78,
            "laboratory": "White Labs",
            "type": "Ale",
        } | version_mock
        respx_mock.get(f"{BASE_URL}/inventory/yeasts/{item_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_yeast_detail(item_id)
        assert isinstance(result, YeastDetail)
        assert result.laboratory == "White Labs"

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^inventory_yeasts(?:_(.+))?$"))
    @pytest.mark.asyncio
    async def test_yeasts_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all yeasts debug data validates correctly."""
        mock_data = load_debug_json(filename)
        
        if filename == "inventory_yeasts.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/inventory/yeasts").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_yeasts_list()
            assert isinstance(result, YeastList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            item_id = filename.replace("inventory_yeasts_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/inventory/yeasts/{item_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_yeast_detail(item_id)
            assert isinstance(result, YeastDetail)
            assert result.id == item_id


class TestBatches:
    @pytest.mark.asyncio
    async def test_get_batches_list_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_response_data = [
            {
                "_id": "batch1",
                "name": "Test Batch",
                "batchNo": 1,
                "recipe": {"name": "Test Recipe", "_id": "recipe1"},
            }
        ]
        respx_mock.get(f"{BASE_URL}/batches").mock(
            return_value=httpx.Response(200, json=mock_response_data)
        )
        result = await client.get_batches_list()
        assert isinstance(result, BatchList)
        assert len(result.root) == 1
        assert result.root[0].id == "batch1"
        assert result.root[0].name == "Test Batch"

    @pytest.mark.asyncio
    async def test_get_batches_list_empty(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        respx_mock.get(f"{BASE_URL}/batches").mock(
            return_value=httpx.Response(200, json=[])
        )
        result = await client.get_batches_list()
        assert isinstance(result, BatchList)
        assert len(result.root) == 0

    @pytest.mark.asyncio
    async def test_get_batch_detail_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        batch_id = "b_detail"
        mock_data = {
            "_id": batch_id,
            "name": "Detailed Batch",
            "status": "Fermenting",
            "recipe": {"name": "Detailed Recipe", "_id": "recipe2"},
            "batchNo": 2,
            "batchNotes": "Mash at 67C\n\nBoil was vigorous",
        } | version_mock
        respx_mock.get(f"{BASE_URL}/batches/{batch_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_batch_detail(batch_id)
        assert isinstance(result, Batch)
        assert result.id == batch_id
        assert result.status == "Fermenting"
        assert result.batch_notes == "Mash at 67C\n\nBoil was vigorous"

    @pytest.mark.asyncio
    async def test_update_batch_detail_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        batch_id = "b_update"
        payload = {"status": "Completed", "measuredFg": 1.010}
        respx_mock.patch(f"{BASE_URL}/batches/{batch_id}").mock(
            return_value=httpx.Response(200)
        )
        await client.update_batch_detail(batch_id, payload)
        assert len(respx_mock.calls) == 1
        request = respx_mock.calls.last.request
        assert request.method == "PATCH"
        assert str(request.url) == f"{BASE_URL}/batches/{batch_id}"
        assert json.loads(request.content) == payload

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^batches(?:_([A-Za-z0-9]+))?$"))
    @pytest.mark.asyncio
    async def test_batches_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all batches debug data validates correctly."""
        mock_data = load_debug_json(filename)
        
        if filename == "batches.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/batches").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_batches_list()
            assert isinstance(result, BatchList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            batch_id = filename.replace("batches_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/batches/{batch_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_batch_detail(batch_id)
            assert isinstance(result, BatchDetail)
            assert result.id == batch_id


class TestRecipes:
    @pytest.mark.asyncio
    async def test_get_recipes_list_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_data = [{"_id": "r1", "name": "My IPA", "type": "All Grain"}]
        respx_mock.get(f"{BASE_URL}/recipes").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_recipes_list()
        assert isinstance(result, RecipeList)
        assert len(result.root) == 1
        assert result.root[0].name == "My IPA"

    @pytest.mark.asyncio
    async def test_get_recipe_detail_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        recipe_id = "r_detail"
        mock_data = {
            "_id": recipe_id,
            "name": "Detailed Recipe",
            "author": "Brewer Joe",
        }
        respx_mock.get(f"{BASE_URL}/recipes/{recipe_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_recipe_detail(recipe_id)
        assert isinstance(result, Recipe)
        assert result.id == recipe_id
        assert result.author == "Brewer Joe"

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^recipes(?:_(.+))?$"))
    @pytest.mark.asyncio
    async def test_recipes_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all recipes debug data validates correctly."""
        mock_data = load_debug_json(filename)
        
        if filename == "recipes.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/recipes").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_recipes_list()
            assert isinstance(result, RecipeList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            recipe_id = filename.replace("recipes_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/recipes/{recipe_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_recipe_detail(recipe_id)
            assert isinstance(result, RecipeDetail)
            assert result.id == recipe_id


class TestMiscellaneous:
    @pytest.mark.asyncio
    async def test_get_miscs_list_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        mock_data = [
            {"_id": "m1", "name": "Irish Moss", "inventory": 50.0, "type": "Fining"}
        ]
        respx_mock.get(f"{BASE_URL}/inventory/miscs").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_miscs_list()
        assert isinstance(result, MiscList)
        assert len(result.root) == 1
        assert result.root[0].type == "Fining"

    @pytest.mark.asyncio
    async def test_get_misc_detail_success(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        item_id = "m_detail"
        mock_data = {
            "_id": item_id,
            "name": "Whirlfloc",
            "notes": "Use 1 tablet per 5 gallons",
        } | version_mock
        respx_mock.get(f"{BASE_URL}/inventory/miscs/{item_id}").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_misc_detail(item_id)
        assert isinstance(result, Misc)
        assert result.id == item_id
        assert result.notes == "Use 1 tablet per 5 gallons"

    @pytest.mark.parametrize("filename,test_id", get_debug_files_by_type(r"^inventory_miscs(?:_(.+))?$"))
    @pytest.mark.asyncio
    async def test_miscs_data_validation(self, client: BrewfatherClient, respx_mock: MockRouter, filename: str, test_id: str):
        """Test that all misc debug data validates correctly."""
        mock_data = load_debug_json(filename)

        if filename == "inventory_miscs.json":
            # Test list endpoint
            respx_mock.get(f"{BASE_URL}/inventory/miscs").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_miscs_list()
            assert isinstance(result, MiscList)
            assert len(result.root) == len(mock_data)
        else:
            # Test detail endpoint - extract ID from filename
            item_id = filename.replace("inventory_miscs_", "").replace(".json", "")
            respx_mock.get(f"{BASE_URL}/inventory/miscs/{item_id}").mock(
                return_value=httpx.Response(200, json=mock_data)
            )
            result = await client.get_misc_detail(item_id)
            assert isinstance(result, Misc)
            assert result.id == item_id


class TestPagination:
    """Tests for the cursor-based pagination in _get_paginated_list."""

    @pytest.mark.asyncio
    async def test_single_page_fewer_than_limit(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """When API returns fewer items than limit, no second page is fetched."""
        mock_data = [
            {"_id": f"f{i}", "name": f"Malt {i}", "inventory": 1.0, "type": "Grain"}
            for i in range(3)
        ]
        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
            return_value=httpx.Response(200, json=mock_data)
        )
        result = await client.get_fermentables_list()
        assert isinstance(result, FermentableList)
        assert len(result.root) == 3
        # Only one request should have been made
        assert len(respx_mock.calls) == 1

    @pytest.mark.asyncio
    async def test_multi_page_pagination(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """When first page is full (count == limit), a second page is fetched."""
        # The default limit in _get_paginated_list is 50
        page_size = 50

        page1_data = [
            {"_id": f"f{i:03d}", "name": f"Malt {i}", "inventory": 1.0, "type": "Grain"}
            for i in range(page_size)
        ]
        page2_data = [
            {"_id": f"f{i:03d}", "name": f"Malt {i}", "inventory": 1.0, "type": "Grain"}
            for i in range(page_size, page_size + 10)
        ]

        call_count = 0

        def side_effect(request):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return httpx.Response(200, json=page1_data)
            else:
                return httpx.Response(200, json=page2_data)

        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(side_effect=side_effect)

        result = await client.get_fermentables_list()
        assert isinstance(result, FermentableList)
        assert len(result.root) == page_size + 10
        assert call_count == 2

        # Verify the second request used start_after
        second_request = respx_mock.calls[1].request
        assert "start_after" in str(second_request.url)
        assert f"f{page_size - 1:03d}" in str(second_request.url)

    @pytest.mark.asyncio
    async def test_three_page_pagination(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """Verify pagination works across three pages."""
        page_size = 50

        pages = [
            [
                {"_id": f"f{p * page_size + i:03d}", "name": f"Malt {p * page_size + i}", "inventory": 1.0, "type": "Grain"}
                for i in range(page_size)
            ]
            for p in range(2)
        ]
        # Third page with fewer items (last page)
        pages.append([
            {"_id": f"f{2 * page_size + i:03d}", "name": f"Malt {2 * page_size + i}", "inventory": 1.0, "type": "Grain"}
            for i in range(5)
        ])

        call_count = 0

        def side_effect(request):
            nonlocal call_count
            page_idx = call_count
            call_count += 1
            return httpx.Response(200, json=pages[page_idx])

        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(side_effect=side_effect)

        result = await client.get_fermentables_list()
        assert len(result.root) == 2 * page_size + 5
        assert call_count == 3

    @pytest.mark.asyncio
    async def test_pagination_respects_max_pages(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """When max_pages is reached, pagination stops even if more data exists."""
        page_size = 50

        # Always return a full page (simulating unlimited data)
        def side_effect(request):
            return httpx.Response(200, json=[
                {"_id": f"f{i}", "name": f"Malt {i}", "inventory": 1.0, "type": "Grain"}
                for i in range(page_size)
            ])

        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(side_effect=side_effect)

        result = await client.get_fermentables_list()
        # max_pages is 10, so we get 10 pages * 50 items = 500 items
        # (but items will have duplicate IDs since mock returns same data - that's OK for this test)
        assert len(result.root) == page_size * client.max_pages
        assert len(respx_mock.calls) == client.max_pages

    @pytest.mark.asyncio
    async def test_pagination_empty_first_page(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """When first page is empty, no further pages are fetched."""
        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
            return_value=httpx.Response(200, json=[])
        )
        result = await client.get_fermentables_list()
        assert len(result.root) == 0
        assert len(respx_mock.calls) == 1

    @pytest.mark.asyncio
    async def test_pagination_exact_page_boundary(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """When results exactly fill one page, a second empty page is fetched."""
        page_size = 50
        full_page = [
            {"_id": f"f{i:03d}", "name": f"Malt {i}", "inventory": 1.0, "type": "Grain"}
            for i in range(page_size)
        ]

        call_count = 0

        def side_effect(request):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return httpx.Response(200, json=full_page)
            else:
                return httpx.Response(200, json=[])

        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(side_effect=side_effect)

        result = await client.get_fermentables_list()
        assert len(result.root) == page_size
        # Two calls: first returns full page, second returns empty
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_pagination_with_custom_params(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """Pagination preserves custom query params like inventory_exists."""
        mock_data = [
            {"_id": "f1", "name": "Malt", "inventory": 5.0, "type": "Grain"}
        ]
        respx_mock.get(f"{BASE_URL}/inventory/fermentables").mock(
            return_value=httpx.Response(200, json=mock_data)
        )

        params = ListQueryParams()
        params.inventory_exists = True
        result = await client.get_fermentables_list(params)

        assert len(result.root) == 1
        first_request = respx_mock.calls[0].request
        assert "inventory_exists=true" in str(first_request.url)

    @pytest.mark.asyncio
    async def test_pagination_start_after_carries_filters(
        self, client: BrewfatherClient, respx_mock: MockRouter
    ):
        """On subsequent pages, query filters (inventory_exists etc.) are preserved."""
        page_size = 50

        page1_data = [
            {"_id": f"h{i:03d}", "name": f"Hop {i}", "inventory": 10.0, "alpha": 5.0, "type": "Pellet"}
            for i in range(page_size)
        ]
        page2_data = [
            {"_id": f"h{page_size + i:03d}", "name": f"Hop {page_size + i}", "inventory": 10.0, "alpha": 5.0, "type": "Pellet"}
            for i in range(3)
        ]

        call_count = 0

        def side_effect(request):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return httpx.Response(200, json=page1_data)
            else:
                return httpx.Response(200, json=page2_data)

        respx_mock.get(f"{BASE_URL}/inventory/hops").mock(side_effect=side_effect)

        params = ListQueryParams()
        params.inventory_exists = True
        result = await client.get_hops_list(params)

        assert len(result.root) == page_size + 3
        # Verify second request still has inventory_exists filter
        second_request = respx_mock.calls[1].request
        assert "inventory_exists=true" in str(second_request.url)
        assert "start_after" in str(second_request.url)


class TestLazyCredentials:
    """Credentials are read on first use, so the server can be imported without them."""

    @pytest.fixture(autouse=True)
    def no_credentials(self, monkeypatch):
        monkeypatch.delenv("BREWFATHER_API_USER_ID", raising=False)
        monkeypatch.delenv("BREWFATHER_API_KEY", raising=False)

    def test_constructor_without_credentials_does_not_raise(self):
        BrewfatherClient()

    def test_auth_without_credentials_raises_auth_failed_naming_both_variables(self):
        client = BrewfatherClient()
        with pytest.raises(BrewfatherError, match="BREWFATHER_API_USER_ID") as excinfo:
            _ = client.auth
        assert "BREWFATHER_API_KEY" in str(excinfo.value)
        assert excinfo.value.codes == [ErrorCode.AUTH_FAILED]

    def test_credentials_set_after_construction_are_used(self, monkeypatch):
        client = BrewfatherClient()
        monkeypatch.setenv("BREWFATHER_API_USER_ID", "testuser")
        monkeypatch.setenv("BREWFATHER_API_KEY", "testkey")
        assert isinstance(client.auth, httpx.BasicAuth)

    def test_importing_server_without_credentials_succeeds(self):
        # Empty, not removed: server.py calls load_dotenv(), which would read the
        # real .env, and load_dotenv does not override variables that already exist.
        env = {
            **os.environ,
            "PYTHONPATH": "src",
            "BREWFATHER_API_USER_ID": "",
            "BREWFATHER_API_KEY": "",
        }
        result = subprocess.run(
            [sys.executable, "-c", "import brewfather_mcp.server"],
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr


# Shapes seen in the real account (2026-12-07). One odd item must not break a whole list.


def test_hop_list_accepts_item_without_type_and_alpha():
    hops = HopList.model_validate([
        {"_id": "h1", "name": "Citra", "alpha": 12, "type": "Pellet", "inventory": 10},
        {"_id": "h2", "name": "Made through the API", "inventory": None},
    ])
    assert hops.root[1].type is None and hops.root[1].alpha is None


def test_fermentable_and_yeast_lists_accept_item_without_type():
    assert FermentableList.model_validate([{"_id": "f1", "name": "Pale"}]).root[0].type is None
    assert YeastList.model_validate([{"_id": "y1", "name": "US-05"}]).root[0].type is None


def test_water_without_ph_values():
    from brewfather_mcp.types.base import WaterSettings

    for name in ("mash_ph", "acid_ph_adjustment", "sparge_acid_ph_adjustment"):
        assert not WaterSettings.model_fields[name].is_required()


@pytest.mark.asyncio
async def test_detail_keeps_the_whole_api_response(client: BrewfatherClient, respx_mock: MockRouter):
    body = {"_id": "h1", "name": "Citra", "alpha": 12.0, "zzFieldNoModelDeclares": {"a": [1, 2]}}
    respx_mock.get(f"{BASE_URL}/inventory/hops/h1").mock(return_value=httpx.Response(200, json=body))
    hop = await client.get_hop_detail("h1")
    assert hop.alpha == 12.0
    assert hop.api_data == body


def test_partial_equipment_and_style_keep_every_field():
    """A profile or style without some fields once lost everything but its name:
    the field was a union with a strict detail model, and pydantic fell back to the
    name-only model without an error."""
    recipe = RecipeDetail.model_validate({
        "_id": "r1", "name": "R", "type": "All Grain",
        "equipment": {"name": "G30", "boilSize": 17.58, "mashTunLoss": 0},  # no spargeTemperature etc.
        "style": {"name": "American IPA", "category": "IPA", "ibuMin": 40, "zzStyleField": "x"},
    })
    assert recipe.equipment.boil_size == 17.58
    assert recipe.equipment.sparge_temperature is None
    assert recipe.equipment.model_dump(by_alias=True)["mashTunLoss"] == 0  # undeclared, kept
    assert (recipe.style.category, recipe.style.ibu_min, recipe.style.ibu_max) == ("IPA", 40, None)
    assert recipe.style.model_extra == {"zzStyleField": "x"}


def test_equipment_and_style_without_a_name():
    recipe = RecipeDetail.model_validate({
        "_id": "r1", "name": "R", "type": "All Grain", "equipment": {"boilTime": 60}, "style": {},
    })
    assert recipe.equipment.name is None and recipe.equipment.boil_time == 60
    assert recipe.style.name is None


@pytest.mark.asyncio
async def test_recipe_data_is_the_raw_response(client: BrewfatherClient, respx_mock: MockRouter):
    body = {"_id": "r1", "name": "T", "water": {"source": {"name": "Partial"}}}
    respx_mock.get(f"{BASE_URL}/recipes/r1").mock(return_value=httpx.Response(200, json=body))
    assert await client.get_recipe_data("r1") == body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, body, call, field",
    [
        (
            "recipes/r1",
            {"_id": "r1", "name": "Canary", "miscs": [{"name": "Gelatin", "amount": "x"}]},
            lambda client: client.get_recipe_detail("r1"),
            "miscs[Gelatin].amount",
        ),
        (
            "inventory/miscs",
            [{"_id": "m1", "name": "Gelatin", "use": "Nowhere"}],
            lambda client: client.get_miscs_list(),
            "[Gelatin].use",
        ),
        (
            "batches/b1/readings",
            [{"name": "iSpindel", "time": "never"}],
            lambda client: client.get_batch_readings("b1"),
            "[iSpindel].",
        ),
    ],
)
async def test_unreadable_response_names_the_item(
    client: BrewfatherClient, respx_mock: MockRouter, path, body, call, field
):
    respx_mock.get(url__startswith=f"{BASE_URL}/{path}").mock(
        return_value=httpx.Response(200, json=body)
    )
    with pytest.raises(UnreadableResponse) as caught:
        await call(client)
    assert field in unexpected_error(caught.value).problems[0].got


@pytest.mark.asyncio
async def test_response_that_is_not_json(client: BrewfatherClient, respx_mock: MockRouter):
    respx_mock.get(f"{BASE_URL}/recipes/r1").mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(UnreadableResponse) as caught:
        await client.get_recipe_detail("r1")
    assert "json_invalid" in unexpected_error(caught.value).problems[0].got
