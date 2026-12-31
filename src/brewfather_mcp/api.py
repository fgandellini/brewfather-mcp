from dataclasses import dataclass
from enum import StrEnum
import json
import logging
import os
import httpx
import urllib.parse

from pydantic import BaseModel, ValidationError

from .errors import BrewfatherError, ErrorCode, Problem, UnreadableResponse, show_value

logger = logging.getLogger(__name__)
from .types import (
    FermentableDetail,
    FermentableList,
    HopDetail,
    HopList,
    InventoryCategory,
    MiscDetail,
    MiscList,
    RecipeDetail,
    RecipeList,
    YeastDetail,
    YeastList,
    BatchDetail,
    BatchList,
)
from .types.base import ApiData
from .types.brewtracker import BrewTrackerStatus, BatchReadingsList, LastReading

BASE_URL: str = "https://api.brewfather.app/v2"
LIST_PAGE_SIZE = 50  # API maximum
LIST_MAX_PAGES = 10  # safety limit; one list call reads at most 500 items

@dataclass(frozen=True)
class _Target:
    """What a request URL points at, for error messages."""

    label: str  # "recipe", "hops inventory item"
    item_id: str | None
    finder: str  # the tool calls that give valid IDs
    scope: str  # API key scope prefix: batches, recipes, inventory
    sub: str | None = None  # readings, readings/last, brewtracker


def _target(url: str) -> _Target:
    path = urllib.parse.urlsplit(url).path.removeprefix("/v2/").strip("/")
    parts = [urllib.parse.unquote(p) for p in path.split("/")]
    if parts[0] == "inventory" and len(parts) > 1:
        kind = parts[1]
        return _Target(
            f"{kind} inventory item",
            parts[2] if len(parts) > 2 else None,
            f'list_inventory(kind="{kind}", name=..., in_stock_only=false)',
            "inventory",
        )
    if parts[0] == "recipes":
        return _Target(
            "recipe", parts[1] if len(parts) > 1 else None,
            "find_recipes(name=...) or list_recipes()", "recipes",
        )
    return _Target(
        "batch", parts[1] if len(parts) > 1 else None,
        "find_batches(name=...) or list_batches()", "batches",
        "/".join(parts[2:]) or None,
    )


def _response_body(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return response.text.strip()


def _retry_after_text(retry_after: str | None) -> str:
    if not retry_after:
        return "wait a few minutes before the next call"
    if retry_after.isdigit():
        return f"wait {retry_after} seconds before the next call"
    return f"wait until {retry_after} before the next call"  # Retry-After may be an HTTP-date


def _not_found(target: _Target) -> Problem:
    if target.sub == "readings/last" or target.sub == "readings":
        return Problem(
            ErrorCode.NOT_FOUND,
            field="batch_id",
            got=target.item_id,
            expected="a batch that has at least one sensor reading",
            fix=(
                f"check the ID with {target.finder}; a batch without a connected "
                "device has no readings"
            ),
        )
    if target.sub == "brewtracker":
        return Problem(
            ErrorCode.NOT_FOUND,
            field="batch_id",
            got=target.item_id,
            expected="a batch with a brew tracker",
            fix=(
                f"check the ID with {target.finder}; the brew tracker exists only after "
                "brew day was started in the Brewfather app"
            ),
        )
    return Problem(
        ErrorCode.NOT_FOUND,
        field=f"{target.label} ID",
        got=target.item_id,
        expected=f"the _id of an existing {target.label}",
        fix=f"get a valid ID with {target.finder}, then retry",
    )


def http_error(response: httpx.Response) -> BrewfatherError:
    """Describe an HTTP error answer of the Brewfather API."""
    request = response.request
    target = _target(str(request.url))
    status = response.status_code
    if status == 429:
        return BrewfatherError(
            Problem(
                ErrorCode.RATE_LIMITED,
                got=f"HTTP 429, Retry-After: {response.headers.get('Retry-After')}",
                expected="at most 500 calls per hour per API key",
                fix=_retry_after_text(response.headers.get("Retry-After")),
            )
        )
    if status == 401:
        return BrewfatherError(
            Problem(
                ErrorCode.AUTH_FAILED,
                got="HTTP 401 Unauthorized",
                expected="valid BREWFATHER_API_USER_ID and BREWFATHER_API_KEY",
                fix="the caller cannot fix this; tell the user to check the API credentials of the MCP server",
            )
        )
    if status == 403:
        scope = f"{target.scope}.{'read' if request.method == 'GET' else 'write'}"
        return BrewfatherError(
            Problem(
                ErrorCode.PERMISSION_DENIED,
                got="HTTP 403 Forbidden",
                expected=f"an API key with the {scope} scope",
                fix=(
                    f"the caller cannot fix this; tell the user to add the {scope} scope "
                    "to the API key in the Brewfather settings"
                ),
            )
        )
    if status == 404:
        return BrewfatherError(_not_found(target))
    if status in (400, 422):
        return BrewfatherError(
            Problem(
                ErrorCode.API_REJECTED,
                field=f"{request.method} {urllib.parse.urlsplit(str(request.url)).path}",
                got=_response_body(response),
                expected="a request that the Brewfather API accepts",
                fix=(
                    "correct what the API message in 'got' names, then retry. The MCP "
                    "checks did not catch this; tell the user so that a check can be added"
                ),
            )
        )
    return BrewfatherError(
        Problem(
            ErrorCode.API_ERROR,
            got=f"HTTP {status}: {show_value(_response_body(response))}",
            expected="a successful answer from the Brewfather API",
            fix="retry in a minute; if it fails again, the Brewfather API may be down",
        )
    )


def created_id(response: str) -> str | None:
    """Read the new item's ID from a create response ({"id": "..."} per the API docs)."""
    try:
        body = json.loads(response)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    return body.get("id") or body.get("_id")


class OrderByDirection(StrEnum):
    ASCENDING = "asc"
    DESCENDING = "desc"

@dataclass
class ListQueryParams:
    inventory_negative: bool | None = None
    complete: bool | None = None
    inventory_exists: bool | None = None
    limit: int | None = None
    start_after: str | None = None
    order_by: str | None = None
    order_by_direction: OrderByDirection | None = None
    status: str | None = None
    include: list[str] | None = None

    def as_query_param_str(self) -> str | None:
        params = []

        if self.inventory_negative is not None:
            params.append(f"inventory_negative={'true' if self.inventory_negative else 'false'}")

        if self.complete is not None:
            params.append(f"complete={'true' if self.complete else 'false'}")

        if self.inventory_exists is not None:
            params.append(f"inventory_exists={'true' if self.inventory_exists else 'false'}")

        if self.status:
            params.append(f"status={urllib.parse.quote_plus(self.status)}")

        if self.include:
            params.append(f"include={urllib.parse.quote(','.join(self.include), safe=',.')}")

        if self.limit:
            params.append(f"limit={self.limit}")

        if self.start_after:
            params.append(f"start_after={urllib.parse.quote_plus(self.start_after)}")

        if self.order_by:
            params.append(f"order_by={urllib.parse.quote_plus(self.order_by)}")

        if self.order_by_direction:
            params.append(f"order_by_direction={self.order_by_direction}")

        if params:
            return "&".join(params)
        else:
            return None

def _parse[T: BaseModel](model_class: type[T], json_response: str) -> T:
    """Validate a response; a failure keeps the raw data, so the error can name the item."""
    try:
        return model_class.model_validate_json(json_response)
    except ValidationError as error:
        try:
            data = json.loads(json_response)
        except ValueError:
            data = None
        raise UnreadableResponse(error, data) from error


class BrewfatherClient:
    """Client for interacting with the Brewfather API."""

    def __init__(self):
        self.max_pages = LIST_MAX_PAGES

    @property
    def auth(self) -> httpx.BasicAuth:
        """Build the credentials on use, so the module can be imported without them."""
        user_id = os.getenv("BREWFATHER_API_USER_ID")
        api_key = os.getenv("BREWFATHER_API_KEY")

        if not user_id or not api_key:
            raise BrewfatherError(
                Problem(
                    ErrorCode.AUTH_FAILED,
                    got="missing credentials",
                    expected="BREWFATHER_API_USER_ID and BREWFATHER_API_KEY in the server environment",
                    fix="the caller cannot fix this; tell the user to set both variables for the MCP server",
                )
            )

        return httpx.BasicAuth(user_id, api_key)

    def _check_response(self, response: httpx.Response) -> None:
        if response.is_error:
            raise http_error(response)

    async def _make_request(self, url: str) -> str:
        async with httpx.AsyncClient(auth=self.auth) as client:
            response = await client.get(url)
            self._check_response(response)
            # Write response to a file for debugging when debug mode is enabled
            if os.getenv("BREWFATHER_MCP_DEBUG"):
                debug_dir = os.path.join(os.path.dirname(__file__), "..", "..", "debug")
                os.makedirs(debug_dir, exist_ok=True)
                debug_filename = url[len(BASE_URL) + 1:].split('?')[0].replace("/", "_").replace(":", "_") + ".json"
                debug_path = os.path.join(debug_dir, debug_filename)
                with open(debug_path, "w") as debug_file:
                    debug_file.write(response.text)
            return response.text

    @staticmethod
    def _detail[T: ApiData](model_class: type[T], json_response: str) -> T:
        """Parse a detail response and keep the whole response on the model."""
        item = _parse(model_class, json_response)
        item._api_data = json.loads(json_response)
        return item

    async def _make_patch_request(self, url: str, data: dict) -> None:
        async with httpx.AsyncClient(auth=self.auth) as client:
            response = await client.patch(url, json=data)
            self._check_response(response)

    async def _make_post_request(self, url: str, data: dict) -> str:
        async with httpx.AsyncClient(auth=self.auth) as client:
            response = await client.post(url, json=data)
            self._check_response(response)
            return response.text

    def _build_url(
        self,
        endpoint: str,
        id: str | None = None,
        query_params: ListQueryParams | None = None,
    ) -> str:
        """Build a URL for the Brewfather API.

        Args:
            endpoint: The API endpoint (e.g., 'recipes', 'batches', 'inventory/fermentables')
            id: Optional ID for detail endpoints
            query_params: Optional query parameters
        """
        url = f"{BASE_URL}/{endpoint}"
        if id:
            url = f"{url}/{id}"
        if query_params:
            url += f"?{query_params.as_query_param_str()}"
        return url

    async def _get_paginated_list(
        self,
        endpoint: str,
        model_class,
        query_params: ListQueryParams | None = None,
    ):
        """Fetch all pages of a list endpoint using cursor pagination.

        Args:
            endpoint: The API endpoint to query
            model_class: The Pydantic model class to validate responses
            query_params: Query parameters including filters and limit

        Returns:
            A model instance with all results from all pages
        """
        all_items = []
        current_params = query_params or ListQueryParams()

        # Set a reasonable limit per page if not specified
        if not current_params.limit:
            current_params.limit = LIST_PAGE_SIZE

        page_count = 0
        while page_count < self.max_pages:
            url = self._build_url(endpoint, query_params=current_params)
            json_response = await self._make_request(url)
            page_result = _parse(model_class, json_response)

            # Add items from this page
            all_items.extend(page_result.root)

            # Check if there are more pages
            # If we got fewer items than the limit, we've reached the end
            if len(page_result.root) < current_params.limit:
                break

            # Set start_after to the ID of the last item for next page
            if page_result.root:
                current_params.start_after = page_result.root[-1].id
            else:
                break

            page_count += 1

        if page_count >= self.max_pages:
            logger.warning(
                f"Reached max page limit ({self.max_pages}) for endpoint '{endpoint}'. "
                f"Total items fetched: {len(all_items)}. There may be more items available."
            )

        logger.info(f"Fetched {len(all_items)} total items from '{endpoint}' across {page_count + 1} page(s)")

        # Return a new model instance with all collected items
        return model_class(root=all_items)

    # Inventory endpoints
    async def get_fermentables_list(
        self, query_params: ListQueryParams | None = None
    ) -> FermentableList:
        return await self._get_paginated_list(
            f"inventory/{InventoryCategory.FERMENTABLES}",
            FermentableList,
            query_params
        )

    async def get_fermentable_detail(self, id: str) -> FermentableDetail:
        url = self._build_url(
            f"inventory/{InventoryCategory.FERMENTABLES}", id=id
        )
        json_response = await self._make_request(url)
        return self._detail(FermentableDetail, json_response)

    async def update_inventory(
        self, category: InventoryCategory, id: str, data: dict
    ) -> None:
        url = self._build_url(f"inventory/{category}", id=id)
        await self._make_patch_request(url, data)

    async def create_inventory_item(
        self, category: InventoryCategory, data: dict
    ) -> str:
        url = self._build_url(f"inventory/{category}")
        return await self._make_post_request(url, data)

    async def get_inventory_list(
        self,
        category: InventoryCategory,
        query_params: ListQueryParams | None = None,
    ) -> FermentableList | HopList | MiscList | YeastList:
        model_class = {
            InventoryCategory.FERMENTABLES: FermentableList,
            InventoryCategory.HOPS: HopList,
            InventoryCategory.MISCS: MiscList,
            InventoryCategory.YEASTS: YeastList,
        }[category]
        return await self._get_paginated_list(
            f"inventory/{category}", model_class, query_params
        )

    async def get_inventory_detail(
        self, category: InventoryCategory, id: str
    ) -> FermentableDetail | HopDetail | MiscDetail | YeastDetail:
        getter = {
            InventoryCategory.FERMENTABLES: self.get_fermentable_detail,
            InventoryCategory.HOPS: self.get_hop_detail,
            InventoryCategory.MISCS: self.get_misc_detail,
            InventoryCategory.YEASTS: self.get_yeast_detail,
        }[category]
        return await getter(id)

    # Batch endpoints
    async def get_batches_list(
        self, query_params: ListQueryParams | None = None
    ) -> BatchList:
        return await self._get_paginated_list("batches", BatchList, query_params)

    async def get_batch_detail(self, id: str) -> BatchDetail:
        url = self._build_url("batches", id=id)
        json_response = await self._make_request(url)
        return self._detail(BatchDetail, json_response)

    async def update_batch_detail(self, id: str, data: dict) -> None:
        url = self._build_url("batches", id=id)
        await self._make_patch_request(url, data)

    # Recipe endpoints
    async def get_recipes_list(
        self, query_params: ListQueryParams | None = None
    ) -> RecipeList:
        return await self._get_paginated_list("recipes", RecipeList, query_params)

    async def create_recipe(self, data: dict) -> str:
        return await self._make_post_request(self._build_url("recipes"), data)

    async def update_recipe(self, id: str, data: dict) -> None:
        await self._make_patch_request(self._build_url("recipes", id=id), data)

    async def get_recipe_data(self, id: str) -> dict:
        """The recipe exactly as the API sends it, with no model in between."""
        return json.loads(await self._make_request(self._build_url("recipes", id=id)))

    async def get_recipe_detail(self, id: str) -> RecipeDetail:
        url = self._build_url("recipes", id=id)
        json_response = await self._make_request(url)
        return self._detail(RecipeDetail, json_response)

    # Add similar patterns for other inventory types (hops, yeasts, miscs)...
    async def get_hops_list(
        self, query_params: ListQueryParams | None = None
    ) -> HopList:
        return await self._get_paginated_list(
            f"inventory/{InventoryCategory.HOPS}",
            HopList,
            query_params
        )
    
    async def get_hop_detail(self, id: str) -> HopDetail:
        url = self._build_url(
            f"inventory/{InventoryCategory.HOPS}", id=id
        )
        json_response = await self._make_request(url)
        return self._detail(HopDetail, json_response)
    
    async def get_yeasts_list(
        self, query_params: ListQueryParams | None = None
    ) -> YeastList:
        return await self._get_paginated_list(
            f"inventory/{InventoryCategory.YEASTS}",
            YeastList,
            query_params
        )
    
    async def get_yeast_detail(self, id: str) -> YeastDetail:
        url = self._build_url(
            f"inventory/{InventoryCategory.YEASTS}", id=id
        )
        json_response = await self._make_request(url)
        return self._detail(YeastDetail, json_response)
    
    async def get_miscs_list(
        self, query_params: ListQueryParams | None = None
    ) -> MiscList:
        return await self._get_paginated_list(
            f"inventory/{InventoryCategory.MISCS}",
            MiscList,
            query_params
        )

    async def get_misc_detail(self, id: str) -> MiscDetail:
        url = self._build_url(
            f"inventory/{InventoryCategory.MISCS}", id=id
        )
        json_response = await self._make_request(url)
        return self._detail(MiscDetail, json_response)
    
    # Brewtracker endpoints
    async def get_batch_brewtracker(self, batch_id: str) -> BrewTrackerStatus:
        """Get brewtracker status for a batch"""
        url = self._build_url("batches", id=f"{batch_id}/brewtracker")
        json_response = await self._make_request(url)
        return self._detail(BrewTrackerStatus, json_response)
    
    async def get_batch_readings(self, batch_id: str) -> BatchReadingsList:
        """Get all readings for a batch"""
        url = self._build_url("batches", id=f"{batch_id}/readings")
        json_response = await self._make_request(url)
        return _parse(BatchReadingsList, json_response)
    
    async def get_batch_last_reading(self, batch_id: str) -> LastReading:
        """Get last reading for a batch"""
        url = self._build_url("batches", id=f"{batch_id}/readings/last")
        json_response = await self._make_request(url)
        return self._detail(LastReading, json_response)
