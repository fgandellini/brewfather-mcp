import asyncio
import logging

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.prompts.base import Message
from mcp.types import TextContent

from brewfather_mcp.api import (
    LIST_MAX_PAGES,
    LIST_PAGE_SIZE,
    BrewfatherClient,
    ListQueryParams,
    OrderByDirection,
    created_id,
)
from brewfather_mcp.inventory import (
    get_fermentables_summary,
    get_hops_summary,
    get_yeast_summary,
    get_miscs_summary,
)
from brewfather_mcp.types import (
    YeastForm
)
from brewfather_mcp.types.yeast import YeastType, Flocculation
from brewfather_mcp.types.batch import BatchStatus
from brewfather_mcp.types.recipe import RecipeType
from brewfather_mcp.types.hop import HopUse, HopForm, HopUsage
from brewfather_mcp.types.misc import MiscUse, MiscType
from brewfather_mcp.types.fermentable import FermentableType, FermentableGrainGroup
from brewfather_mcp.types.base import MashStepType, FermentationStepType
from brewfather_mcp.formatter import format_api_data, format_recipe_details
from brewfather_mcp.readings import downsample_readings, parse_day
from brewfather_mcp import templates
from brewfather_mcp.utils import format_day, format_day_or_time, format_time
from brewfather_mcp.consistency import (
    duplicate_name_problem,
    gravity_problem,
    negative_stock_problem,
    recipe_ingredient_problems,
)
from brewfather_mcp.errors import (
    BrewfatherError,
    ErrorCode,
    Problem,
    format_error,
    tool_errors,
    unexpected_error,
)
from brewfather_mcp.types import InventoryCategory
from brewfather_mcp.validation import (
    INVENTORY_FIELDS,
    number_problem,
    parse_inventory_kind,
    raise_if_any,
    require_number,
    validate_batch_update,
    validate_inventory_fields,
    validate_recipe_payload,
)
from typing import Optional


logger = logging.getLogger(__name__)

mcp = FastMCP("BrewfatherMCP")

_ = load_dotenv()

brewfather_client = BrewfatherClient()


def brewfather_tool(name: str, description: str):
    """Register an MCP tool with the shared error handling (see errors.py).

    Every tool uses this instead of @mcp.tool; tests/test_contract.py checks it.
    """

    def register(fn):
        wrapped = tool_errors(fn)
        mcp.tool(name=name, description=description)(wrapped)
        return wrapped

    return register


@mcp.prompt(
    name="suggest_beer_styles",
    description="Ask to list all the possible BJCP styles based on the inventory.",
)
async def styles_based_inventory_prompt() -> list[Message]:
    assistant = Message(
        content=TextContent(
            type="text",
            text="""You are an experienced homebrewer with deep knowledge of the brewing process at homebrewer level, ingredients and styles.
            You are not focused on give a full recipe, just an overview of what styles are possible based on ingredients we already have in the inventory and by acquiring extra ingredients.
            Try to optimize the usage of the ingredients on inventory but  don't go out of the style, suggest acquiring new ingredients to stay inside the style guidelines.
            """,
        ),
        role="assistant",
    )
    role = "user"
    content = TextContent(
        type="text",
        text="""What are the styles I can brew with my Brewfather inventory?
        Don't be limit to the items in the inventory, but try to use as much as possible from the inventory.
        Use styles from the latest BJCP.
        """,
    )

    return [assistant, Message(content, role=role)]


FULL_DATA_NOTE = (
    "The output ends with every field of the API response (ALL API FIELDS), also the fields "
    "that the summary does not show."
)


@brewfather_tool(
    name="list_inventory_categories",
    description="Lists the inventory categories and the kind value that the inventory tools take.",
)
async def inventory_categories() -> str:
    return """kind | contents | stock unit
fermentables | grains, malts, sugars, extracts, adjuncts | kg
hops | hops | g
miscs | water agents, finings, spices, herbs, flavors | the item's unit
yeasts | yeasts and other cultures | the item's unit
"""

@brewfather_tool(
    name="get_fermentable_detail",
    description="Detailed information of the fermentable item. " + FULL_DATA_NOTE,
)
async def read_fermentable_detail(identifier: str) -> str:
    logger.info("received request")

    item = await brewfather_client.get_fermentable_detail(identifier)
    return f"Fermentable: {item.name} (ID {item.id})\n\n" + format_api_data(item.api_data)



@brewfather_tool(
    name="get_hop_detail",
    description="Detailed information about a specific hop including origin, characteristics, oil composition, and storage details. " + FULL_DATA_NOTE,
)
async def read_hops_detail(identifier: str) -> str:
    logger.info("received request")

    item = await brewfather_client.get_hop_detail(identifier)
    return f"Hop: {item.name} (ID {item.id})\n\n" + format_api_data(item.api_data)



@brewfather_tool(
    name="get_yeast_detail",
    description="Detailed information about a specific yeast including manufacturer, specifications, temperature range, and storage details. " + FULL_DATA_NOTE,
)
async def read_yeasts_detail(identifier: str) -> str:
    logger.info("received request")

    item = await brewfather_client.get_yeast_detail(identifier)
    return f"Yeast: {item.name} (ID {item.id})\n\n" + format_api_data(item.api_data)



@brewfather_tool(
    name="inventory_summary",
    description="Creates a comprehensive overview of all inventory items including fermentables, hops, yeasts and miscellaneous items.",
)
async def inventory_summary() -> str:
    ctx = mcp.get_context()
    sections = (
        ("Fermentables", get_fermentables_summary),
        ("Hops", get_hops_summary),
        ("Yeasts", get_yeast_summary),
        ("Miscellaneous Items", get_miscs_summary),
    )
    parts: list[str] = []
    failures: list[BrewfatherError] = []
    for title, summarize in sections:
        try:
            items = await summarize(brewfather_client)
        except BrewfatherError as error:
            failures.append(error)
            parts.append(f"{title}: NOT AVAILABLE\n{format_error(error)}\n")
            continue
        except Exception as error:
            logger.exception(f"Error getting {title} summary")
            failure = unexpected_error(error)
            failures.append(failure)
            parts.append(f"{title}: NOT AVAILABLE\n{format_error(failure)}\n")
            continue
        logger.info(f"{title} summary: {len(items)} items")
        lines = [f"{title}:\n"]
        for item in items:
            lines.extend(f"{k}: {v}" for k, v in item.items())
            lines.append("")
        parts.append("\n".join(lines))
    if len(failures) == len(sections):
        raise failures[0]

    await ctx.info("API data gathered")
    await ctx.report_progress(100, 100)
    return "\n---\n".join(parts)


BATCH_LIST_INCLUDE = [
    "measuredOg", "measuredFg", "measuredAbv", "estimatedOg", "estimatedFg", "estimatedIbu",
]


DATES_NOTE = (
    "Times show their zone (for example CEST). Values with no time are days, not midnight."
)


def _format_batch_stats(item) -> str:
    stats = [
        f"{label} {fmt.format(value)}"
        for label, fmt, value in (
            ("OG", "{:.3f}", item.measured_og if item.measured_og is not None else item.estimated_og),
            ("FG", "{:.3f}", item.measured_fg if item.measured_fg is not None else item.estimated_fg),
            ("ABV", "{:.1f}%", item.measured_abv),
            ("IBU", "{:.0f}", item.estimated_ibu),
        )
        if value is not None
    ]
    return " | ".join(stats) + "\n" if stats else ""


def _format_batch_summary(item) -> str:
    brew_date_str = (
        format_day(item.brew_date)
        if item.brew_date
        else "N/A"
    )
    return f"""ID: {item.id}
Name: {item.name}
Batch Number: {item.batch_no or 'N/A'}
Status: {item.status or 'N/A'}
Brewer: {item.brewer or 'N/A'}
Brew Date: {brew_date_str}
Recipe Name: {item.recipe_name}
{_format_batch_stats(item)}"""


def _format_recipe_summary(item) -> str:
    return f"""ID: {item.id}
Name: {item.name}
Author: {item.author or 'N/A'}
Style: {(item.style and item.style.name) or 'N/A'}
Type: {item.type or 'N/A'}
{_format_recipe_stats(item)}"""


def _format_recipe_stats(item) -> str:
    stats = [
        (label, fmt.format(value))
        for label, fmt, value in (
            ("OG", "{:.3f}", item.og),
            ("FG", "{:.3f}", item.fg),
            ("IBU", "{:.0f}", item.ibu),
            ("ABV", "{:.1f}%", item.abv),
            ("Color", "{:.1f} SRM", item.color),
        )
        if value is not None
    ]
    return " | ".join(f"{label} {value}" for label, value in stats) + "\n" if stats else ""


RECIPE_LIST_INCLUDE = ["og", "fg", "ibu", "abv", "color"]


def _truncation_note(data) -> str:
    """Warn when a list was cut at the page limit, so 'no match' cannot be trusted."""
    limit = LIST_PAGE_SIZE * LIST_MAX_PAGES
    if len(data.root) >= limit:
        return (
            f"\nOnly the first {limit} items were searched; results may be incomplete."
        )
    return ""


def _ordering_problems(
    params: ListQueryParams, order_by: Optional[str], order_by_direction: Optional[str]
) -> list[Problem]:
    """Copy ordering options onto params; return the problems with them."""
    problems = []
    if order_by_direction and order_by_direction not in ("asc", "desc"):
        problems.append(
            Problem(
                ErrorCode.INVALID_FIELD,
                field="order_by_direction",
                got=order_by_direction,
                expected="asc or desc",
            )
        )
    elif order_by_direction and not order_by:
        problems.append(
            Problem(
                ErrorCode.MISSING_FIELD,
                field="order_by",
                expected="a field to order by when order_by_direction is given",
                fix="add order_by (for example name), or leave out order_by_direction",
            )
        )
    else:
        params.order_by = order_by or None
        params.order_by_direction = (
            OrderByDirection(order_by_direction) if order_by_direction else None
        )
    return problems


def _apply_ordering(
    params: ListQueryParams, order_by: Optional[str], order_by_direction: Optional[str]
) -> None:
    raise_if_any(_ordering_problems(params, order_by, order_by_direction))


def _batch_list_params(
    status: Optional[str], order_by: Optional[str], order_by_direction: Optional[str]
) -> ListQueryParams:
    params = ListQueryParams(include=BATCH_LIST_INCLUDE)
    problems = _ordering_problems(params, order_by, order_by_direction)
    if status:
        valid = [s.value for s in BatchStatus]
        if status in valid:
            params.status = status
        else:
            problems.append(
                Problem(
                    ErrorCode.INVALID_FIELD,
                    field="status",
                    got=status,
                    expected=f"one of {', '.join(valid)}",
                )
            )
    raise_if_any(problems)
    return params


def _name_matches(item, name: Optional[str]) -> bool:
    return not name or name.lower() in (item.name or "").lower()


def _ordered(items: list, field: str, descending: bool) -> list:
    """Items ordered by an API field name; text ignores case, missing values go last."""
    def value(item):
        found = item.model_dump(by_alias=True).get(field)
        return found.casefold() if isinstance(found, str) else found

    present = [i for i in items if value(i) is not None]
    missing = [i for i in items if value(i) is None]
    return sorted(present, key=value, reverse=descending) + missing


# Batch Endpoints
@brewfather_tool(
    name="list_batches",
    description=(
        "Lists all brew batches. Optional status (Planning, Brewing, Fermenting, Conditioning, "
        "Completed, Archived), order_by (a batch field such as brewDate or name) and "
        "order_by_direction (asc or desc). " + DATES_NOTE
    ),
)
async def read_batches_list(
    status: Optional[str] = None,
    order_by: Optional[str] = None,
    order_by_direction: Optional[str] = None,
) -> str:
    logger.info("received request for batches list")
    params = _batch_list_params(status, order_by, order_by_direction)
    data = await brewfather_client.get_batches_list(params)
    formatted_response = [_format_batch_summary(item) for item in data.root]
    return "---\n".join(formatted_response) if formatted_response else "No batches found."


@brewfather_tool(
    name="find_batches",
    description=(
        "Searches batches. name is a case-insensitive part of the batch name; status is one of "
        "Planning, Brewing, Fermenting, Conditioning, Completed, Archived. Both are optional. "
        "Optional order_by (a batch field such as brewDate or name) and order_by_direction "
        "(asc or desc). " + DATES_NOTE
    ),
)
async def find_batches(
    name: Optional[str] = None,
    status: Optional[str] = None,
    order_by: Optional[str] = None,
    order_by_direction: Optional[str] = None,
) -> str:
    logger.info(f"received request to find batches: name={name!r} status={status!r}")
    params = _batch_list_params(status, order_by, order_by_direction)
    data = await brewfather_client.get_batches_list(params)
    found = [_format_batch_summary(i) for i in data.root if _name_matches(i, name)]
    body = "---\n".join(found) if found else "No batches found."
    return body + _truncation_note(data)


@brewfather_tool(
    name="get_batch_detail",
    description="Get detailed information for a specific batch. " + DATES_NOTE + " " + FULL_DATA_NOTE,
)
async def read_batch_detail(batch_id: str) -> str:
    logger.info(f"received request for batch detail: {batch_id}")
    item = await brewfather_client.get_batch_detail(batch_id)
    brew_date_str = (
        format_day(item.brew_date)
        if item.brew_date
        else "N/A"
    )
    # Format dates
    fermentation_start_str = (
        format_day_or_time(item.fermentation_start_date)
        if item.fermentation_start_date
        else "N/A"
    )
    fermentation_end_str = (
        format_day_or_time(item.fermentation_end_date)
        if item.fermentation_end_date
        else "N/A"
    )
    bottling_date_str = (
        format_day_or_time(item.bottling_date)
        if item.bottling_date
        else "N/A"
    )
    
    formatted_response = f"""Batch Details:
==============
ID: {item.id}
Name: {item.name}
Batch Number: {item.batch_no or 'N/A'}
Status: {item.status or 'N/A'}
Brewer: {item.brewer or 'N/A'}
Brewed: {'Yes' if item.brewed else 'No'}

Recipe Information:
------------------
Recipe Name: {getattr(item.recipe, 'name', 'N/A') if item.recipe else 'N/A'}
Recipe ID: {getattr(item.recipe, 'id', getattr(item, 'recipe_id', 'N/A'))}

Schedule:
---------
Brew Date: {brew_date_str}
Fermentation Start: {fermentation_start_str}
Fermentation End: {fermentation_end_str}
Bottling Date: {bottling_date_str}

Gravity & Alcohol:
-----------------
Original Gravity (OG): {item.measured_og or item.og or 'N/A'}
Final Gravity (FG): {item.measured_fg or item.fg or 'N/A'}
ABV: {item.measured_abv or item.abv or 'N/A'}%

Carbonation:
-----------
Type: {item.carbonation_type or 'N/A'}
Level: {item.carbonation_level or (item.recipe.carbonation if item.recipe else None) or 'N/A'} volumes

Tags: {', '.join(item.tags) if item.tags else 'None'}
"""
    
    # Add brew day measurements if any exist
    brew_measurements = []
    if item.measured_mash_ph:
        # Mash pH target is typically from water profile
        target_ph = item.recipe.water.mash_ph if item.recipe and item.recipe.water else None
        if target_ph:
            delta = item.measured_mash_ph - target_ph
            brew_measurements.append(f"Mash pH: {item.measured_mash_ph} ({delta:+.2f})")
        else:
            brew_measurements.append(f"Mash pH: {item.measured_mash_ph}")
    
    if item.measured_first_wort_gravity:
        brew_measurements.append(f"First Wort Gravity: {item.measured_first_wort_gravity}")
    
    if item.measured_pre_boil_gravity:
        # Compare to recipe pre-boil gravity
        target_pre_boil = getattr(item.recipe, 'pre_boil_gravity', None) if item.recipe else None
        if target_pre_boil:
            delta = item.measured_pre_boil_gravity - target_pre_boil
            brew_measurements.append(f"Pre-Boil Gravity: {item.measured_pre_boil_gravity} ({delta:+.3f})")
        else:
            brew_measurements.append(f"Pre-Boil Gravity: {item.measured_pre_boil_gravity}")
    
    if item.measured_boil_size:
        # Compare to recipe boil size
        target_boil_size = getattr(item.recipe, 'boil_size', None) if item.recipe else None
        if target_boil_size:
            delta = item.measured_boil_size - target_boil_size
            brew_measurements.append(f"Boil Size: {item.measured_boil_size}L ({delta:+.2f}L)")
        else:
            brew_measurements.append(f"Boil Size: {item.measured_boil_size}L")
    
    if item.measured_post_boil_gravity:
        # Compare to recipe post-boil gravity
        target_post_boil = getattr(item.recipe, 'post_boil_gravity', None) if item.recipe else None
        if target_post_boil:
            delta = item.measured_post_boil_gravity - target_post_boil
            brew_measurements.append(f"Post-Boil Gravity: {item.measured_post_boil_gravity} ({delta:+.3f})")
        else:
            brew_measurements.append(f"Post-Boil Gravity: {item.measured_post_boil_gravity}")
    
    if item.measured_kettle_size:
        brew_measurements.append(f"Kettle Size: {item.measured_kettle_size}L")
    
    if item.measured_og:
        # Compare to recipe OG
        target_og = getattr(item.recipe, 'og', None) if item.recipe else None
        if target_og:
            delta = item.measured_og - target_og
            brew_measurements.append(f"Measured OG: {item.measured_og} ({delta:+.3f})")
        else:
            brew_measurements.append(f"Measured OG: {item.measured_og}")
    
    if item.measured_batch_size:
        # Compare to recipe batch size
        target_batch_size = getattr(item.recipe, 'batch_size', None) if item.recipe else None
        if target_batch_size:
            delta = item.measured_batch_size - target_batch_size
            brew_measurements.append(f"Batch Size: {item.measured_batch_size}L ({delta:+.2f}L)")
        else:
            brew_measurements.append(f"Batch Size: {item.measured_batch_size}L")
    
    if item.measured_fermenter_top_up:
        brew_measurements.append(f"Fermenter Top-Up: {item.measured_fermenter_top_up}L")
    
    if brew_measurements:
        formatted_response += "\nBrew Day Measurements:\n---------------------\n"
        for measurement in brew_measurements:
            formatted_response += f"- {measurement}\n"
    
    # Add fermentation measurements if any exist
    fermentation_measurements = []
    if item.measured_fg:
        # Compare to recipe FG
        target_fg = getattr(item.recipe, 'fg', None) if item.recipe else None
        if target_fg:
            delta = item.measured_fg - target_fg
            fermentation_measurements.append(f"Measured FG: {item.measured_fg} ({delta:+.3f})")
        else:
            fermentation_measurements.append(f"Measured FG: {item.measured_fg}")
    
    if item.measured_abv:
        # Compare to recipe ABV
        target_abv = getattr(item.recipe, 'abv', None) if item.recipe else None
        if target_abv:
            delta = item.measured_abv - target_abv
            fermentation_measurements.append(f"Measured ABV: {item.measured_abv}% ({delta:+.2f}%)")
        else:
            fermentation_measurements.append(f"Measured ABV: {item.measured_abv}%")
    
    if item.measured_attenuation:
        # Compare to recipe attenuation
        target_attenuation = getattr(item.recipe, 'attenuation', None) if item.recipe else None
        if target_attenuation:
            delta = item.measured_attenuation - target_attenuation
            fermentation_measurements.append(f"Measured Attenuation: {item.measured_attenuation}% ({delta:+.2f}%)")
        else:
            fermentation_measurements.append(f"Measured Attenuation: {item.measured_attenuation}%")
    
    if item.measured_bottling_size:
        fermentation_measurements.append(f"Bottling Size: {item.measured_bottling_size}L")
    
    if item.measured_efficiency:
        # Compare to recipe brewhouse efficiency
        target_efficiency = getattr(item.recipe, 'efficiency', None) if item.recipe else None
        if target_efficiency:
            delta = item.measured_efficiency - target_efficiency
            fermentation_measurements.append(f"Overall Efficiency: {item.measured_efficiency}% ({delta:+.2f}%)")
        else:
            fermentation_measurements.append(f"Overall Efficiency: {item.measured_efficiency}%")
    
    if item.measured_mash_efficiency:
        # Compare to recipe mash efficiency
        target_mash_eff = getattr(item.recipe, 'mash_efficiency', None) if item.recipe else None
        if target_mash_eff:
            delta = item.measured_mash_efficiency - target_mash_eff
            fermentation_measurements.append(f"Mash Efficiency: {item.measured_mash_efficiency}% ({delta:+.2f}%)")
        else:
            fermentation_measurements.append(f"Mash Efficiency: {item.measured_mash_efficiency}%")
    
    if item.measured_kettle_efficiency:
        fermentation_measurements.append(f"Kettle Efficiency: {item.measured_kettle_efficiency}%")
    
    if item.measured_conversion_efficiency:
        fermentation_measurements.append(f"Conversion Efficiency: {item.measured_conversion_efficiency}%")
    
    if fermentation_measurements:
        formatted_response += "\nFermentation Measurements:\n-------------------------\n"
        for measurement in fermentation_measurements:
            formatted_response += f"- {measurement}\n"
    
    if item.batch_notes:
        formatted_response += f"\nBatch Notes:\n------------\n{item.batch_notes}\n"

    if item.notes:
        formatted_response += "\nStatus Timeline:\n"
        for note in item.notes:
            note_time = format_time(note.timestamp)
            formatted_response += f"- [{note.type}] {note.note} ({note_time})\n"
    
    if item.measurements:
        formatted_response += "\nMeasurements:\n-------------\n"
        for measurement in item.measurements:
            meas_time = format_time(measurement.time) if hasattr(measurement, 'time') and measurement.time else "N/A"
            comment = f" ({measurement.comment})" if hasattr(measurement, 'comment') and measurement.comment else ""
            formatted_response += f"- {measurement.type}: {measurement.value} {measurement.unit} [{meas_time}]{comment}\n"
    
    if item.measurement_devices:
        formatted_response += "\nMeasurement Devices:\n------------------\n"
        for device in item.measurement_devices:
            device_name = device.get('name', 'Unknown Device')
            device_type = device.get('type', 'N/A')
            formatted_response += f"- {device_name} ({device_type})\n"
    
    # Add recipe details if available
    if item.recipe:
        formatted_response += "\n\n" + "="*50 + "\n"
        formatted_response += "RECIPE DETAILS\n"
        formatted_response += "="*50 + "\n\n"
        formatted_response += format_recipe_details(item.recipe)
    
    # Add batch metadata
    formatted_response += "\n\nBatch Metadata:\n--------------\n"
    formatted_response += f"Batch ID: {item.id}\n"
    formatted_response += "\n" + format_api_data(item.api_data)
    return formatted_response


@brewfather_tool(
    name="update_batch",
    description=(
        "Updates a batch's status or measured values. Gravities are SG (0.1-1.9), "
        "volumes are liters, temperature is Celsius. Pass clear_fields (for example "
        "['measuredFg']) to clear measured values. A measured FG higher than the measured "
        "OG is refused."
    ),
)
async def update_batch(
    batch_id: str,
    status: Optional[str] = None,
    measuredMashPh: Optional[float] = None,
    measuredBoilSize: Optional[float] = None,
    measuredFirstWortGravity: Optional[float] = None,
    measuredPreBoilGravity: Optional[float] = None,
    measuredPostBoilGravity: Optional[float] = None,
    measuredKettleSize: Optional[float] = None,
    measuredOg: Optional[float] = None,
    measuredFermenterTopUp: Optional[float] = None,
    measuredBatchSize: Optional[float] = None,
    measuredFg: Optional[float] = None,
    measuredBottlingSize: Optional[float] = None,
    carbonationTemp: Optional[float] = None,
    clear_fields: Optional[list[str]] = None,
) -> str:
    logger.info(f"received request to update batch: {batch_id}")
    values = {
        "status": status,
        "measuredMashPh": measuredMashPh,
        "measuredBoilSize": measuredBoilSize,
        "measuredFirstWortGravity": measuredFirstWortGravity,
        "measuredPreBoilGravity": measuredPreBoilGravity,
        "measuredPostBoilGravity": measuredPostBoilGravity,
        "measuredKettleSize": measuredKettleSize,
        "measuredOg": measuredOg,
        "measuredFermenterTopUp": measuredFermenterTopUp,
        "measuredBatchSize": measuredBatchSize,
        "measuredFg": measuredFg,
        "measuredBottlingSize": measuredBottlingSize,
        "carbonationTemp": carbonationTemp,
    }
    values = {name: value for name, value in values.items() if value is not None}
    update_data = validate_batch_update(values, clear_fields)
    if problem := await gravity_problem(brewfather_client, batch_id, update_data):
        raise BrewfatherError(problem)
    await brewfather_client.update_batch_detail(batch_id, update_data)
    return f"Batch {batch_id} updated successfully."


# Recipe Endpoints
@brewfather_tool(
    name="list_recipes",
    description=(
        "Lists all recipes. Optional order_by (a recipe field such as name) and "
        "order_by_direction (asc or desc)."
    ),
)
async def read_recipes_list(
    order_by: Optional[str] = None, order_by_direction: Optional[str] = None
) -> str:
    logger.info("received request for recipes list")
    params = ListQueryParams(include=RECIPE_LIST_INCLUDE)
    _apply_ordering(params, order_by, order_by_direction)
    data = await brewfather_client.get_recipes_list(params)
    formatted_response = [_format_recipe_summary(item) for item in data.root]
    return "---\n".join(formatted_response) if formatted_response else "No recipes found."


INGREDIENT_RULES = (
    "Every ingredient in fermentables, hops, miscs and yeasts must be an inventory item "
    "of the same kind: give its _id (from list_inventory with in_stock_only=false) and "
    "its inventory name, plus amount (kg for fermentables, grams for hops). Create "
    "missing items first with create_inventory_item."
)


async def _check_recipe(fields: dict[str, object], *, creating: bool) -> dict[str, object]:
    """Field validation and inventory checks, reported together."""
    problems: list[Problem] = []
    try:
        body = validate_recipe_payload(fields, creating=creating)
    except BrewfatherError as error:
        problems.extend(error.problems)
        body = fields
    problems.extend(await recipe_ingredient_problems(brewfather_client, body))
    if problems:
        raise BrewfatherError(problems)
    return body


TEMPLATE_RULES = (
    "New recipes start from a template recipe (a recipe tagged 'template' in the app): "
    "the server copies its equipment, water, mash, fermentation, formulas, unit defaults "
    "and folder, then applies fields on top. A field in fields replaces the template "
    "value (lists and objects as a whole). template: leave it out for the default "
    f"template (setting {templates.DEFAULT_TEMPLATE_SETTING}, '{templates.DEFAULT_TEMPLATE_NAME}' "
    "if unset); give a template name from list_recipe_templates when the request fits "
    "another one (for example a hop water template for hop water); null only when the "
    "user asks for a recipe without a template. The result says what came from the "
    "template."
)


@brewfather_tool(
    name="list_recipe_templates",
    description="Lists the template recipes that create_recipe can start from (recipes "
    "tagged 'template' in the Brewfather app), with their equipment, and marks the default.",
)
async def list_recipe_templates() -> str:
    found = await templates.list_templates(brewfather_client)
    if not found:
        return (
            f"No recipe has the tag '{templates.TEMPLATE_TAG}'. Tag a recipe in the Brewfather "
            "app to use it as a template."
        )
    default = templates.default_template_name().strip().lower()
    lines = ["Name | ID | equipment | default"]
    for template in found:
        is_default = "yes" if template.name.strip().lower() == default else ""
        lines.append(f"{template.name} | {template.id} | {template.equipment or 'N/A'} | {is_default}")
    return "\n".join(lines)


@brewfather_tool(
    name="create_recipe",
    description=(
        "Creates a new recipe. " + TEMPLATE_RULES + " fields holds recipe properties in "
        "metric units (liters, kg, grams, Celsius, SG): type (Extract, Partial Mash, All "
        "Grain), batchSize, boilSize, boilTime, efficiency, notes, searchTags (the tags the "
        "app shows), fermentables, hops, miscs, yeasts, mash, fermentation, ... Send each "
        "ingredient list complete: a later update_recipe replaces the whole list. "
        + INGREDIENT_RULES + " Calculated values (OG, IBU, color) are not accepted: "
        "Brewfather computes them when the recipe is first opened in the Brewfather app (verified live)."
    ),
)
async def create_recipe(
    name: str, fields: Optional[dict] = None, template: Optional[str] = templates.USE_DEFAULT
) -> str:
    logger.info(f"Tool: create_recipe called for {name!r} with template {template!r}")
    fields = dict(fields or {})
    problems: list[Problem] = []
    if "name" in fields:
        problems.append(
            Problem(
                ErrorCode.CONFLICT,
                field="fields.name",
                got=fields["name"],
                expected="the name only in the name parameter",
                fix="remove 'name' from fields",
            )
        )
        fields.pop("name")
    try:
        caller = validate_recipe_payload({"name": name, **fields}, creating=True)
    except BrewfatherError as error:
        problems.extend(error.problems)
        caller = {"name": name, **fields}

    chosen = copied = None
    if template is not None:
        template_name = (
            templates.default_template_name() if template == templates.USE_DEFAULT else template
        )
        try:
            chosen = await templates.find_template(brewfather_client, template_name)
            copied = await templates.template_fields(brewfather_client, chosen)
        except BrewfatherError as error:
            problems.extend(error.problems)

    body = {**(copied or {}), **caller}
    problems.extend(await recipe_ingredient_problems(brewfather_client, body))
    if problems:
        raise BrewfatherError(problems)

    response = await brewfather_client.create_recipe(body)
    new_id = created_id(response)
    lines = [f"Created recipe {name!r}" + (f" with ID {new_id}." if new_id else f". Response: {response}")]
    if chosen is not None:
        lines.append(templates.describe_copy(chosen, copied or {}, fields))
        lines.extend(templates.equipment_notes(body))
    else:
        lines.append("No template: the recipe has only the fields that you sent.")
    return "\n".join(lines)


@brewfather_tool(
    name="update_recipe",
    description=(
        "Updates a recipe. Only the top-level fields in fields change, and each one replaces "
        "the stored value completely: an ingredient list (fermentables, hops, miscs, yeasts) "
        "replaces the whole list, so send every ingredient you want to keep. Metric units. "
        "Empty ingredient lists are refused. " + INGREDIENT_RULES + " Only author, style "
        "and styleConformity can be cleared with null; send an empty string to clear a text "
        "field. Calculated values (OG, IBU, color) are not accepted: Brewfather recomputes "
        "them when the recipe is opened in the Brewfather app."
    ),
)
async def update_recipe(recipe_id: str, fields: dict) -> str:
    logger.info(f"Tool: update_recipe called for {recipe_id}")
    body = await _check_recipe(fields, creating=False)
    await brewfather_client.update_recipe(recipe_id, body)
    return f"Updated recipe {recipe_id}: {sorted(body)}."


@brewfather_tool(
    name="get_recipe_detail",
    description="Get detailed information for a specific recipe including ingredients, equipment, process details and specifications. " + FULL_DATA_NOTE,
)
async def read_recipe_detail(recipe_id: str) -> str:
    logger.info(f"received request for recipe detail: {recipe_id}")
    item = await brewfather_client.get_recipe_detail(recipe_id)
    return format_recipe_details(item) + "\n" + format_api_data(item.api_data)


@brewfather_tool(
    name="get_misc_detail",
    description="Get detailed information for a specific miscellaneous inventory item. " + DATES_NOTE + " " + FULL_DATA_NOTE,
)
async def read_misc_detail(item_id: str) -> str:
    logger.info(f"received request for miscellaneous item detail: {item_id}")
    item = await brewfather_client.get_misc_detail(item_id)
    return f"Misc: {item.name} (ID {item.id})\n\n" + format_api_data(item.api_data)


# Inventory Update Tools
@brewfather_tool(
    name="set_inventory",
    description=(
        "Changes the stock of an inventory item. kind is one of fermentables, hops, miscs, "
        "yeasts. Give either amount (sets the new total) or adjust (adds a positive or "
        "subtracts a negative quantity), not both. Units: kg for fermentables, grams for "
        "hops, the item's own unit for yeasts and miscs. Stock below zero is refused "
        "unless allow_negative is true."
    ),
)
async def set_inventory(
    kind: str,
    item_id: str,
    amount: Optional[float] = None,
    adjust: Optional[float] = None,
    allow_negative: bool = False,
) -> str:
    logger.info(f"Tool: set_inventory called for {kind} {item_id}")
    category = parse_inventory_kind(kind)
    if (amount is None) == (adjust is None):
        raise BrewfatherError(
            Problem(
                ErrorCode.CONFLICT if amount is not None else ErrorCode.MISSING_FIELD,
                field="amount, adjust",
                got={"amount": amount, "adjust": adjust},
                expected="exactly one of amount (new total) or adjust (change)",
                fix="send amount to set the total, or adjust to add or subtract",
            )
        )
    minimum = None if allow_negative else 0.0
    if amount is not None:
        body = {"inventory": require_number("amount", amount, minimum)}
        summary = f"set to {amount}"
    else:
        body = {"inventory_adjust": require_number("adjust", adjust)}
        summary = f"adjusted by {adjust}"
        if not allow_negative:
            if problem := await negative_stock_problem(
                brewfather_client, category, item_id, body["inventory_adjust"]
            ):
                raise BrewfatherError(problem)
    await brewfather_client.update_inventory(category, item_id, body)
    return f"Inventory of {category} item {item_id} {summary}."


@brewfather_tool(
    name="find_recipes",
    description=(
        "Searches recipes by a case-insensitive part of the recipe name. Optional "
        "order_by (a recipe field such as name) and order_by_direction (asc or desc)."
    ),
)
async def find_recipes(
    name: Optional[str] = None,
    order_by: Optional[str] = None,
    order_by_direction: Optional[str] = None,
) -> str:
    logger.info(f"received request to find recipes: name={name!r}")
    params = ListQueryParams(include=RECIPE_LIST_INCLUDE)
    _apply_ordering(params, order_by, order_by_direction)
    data = await brewfather_client.get_recipes_list(params)
    found = [_format_recipe_summary(i) for i in data.root if _name_matches(i, name)]
    body = "---\n".join(found) if found else "No recipes found."
    return body + _truncation_note(data)


def _join(*parts: object) -> str:
    return " | ".join(str(p) for p in parts if p not in (None, ""))


def _stock(value: float | None) -> str:
    return f"{value or 0:g}"


INVENTORY_LINES = {
    InventoryCategory.FERMENTABLES: (
        "ID | name | stock (kg) | type | supplier",
        lambda i: _join(i.id, i.name, _stock(i.inventory), i.type, i.supplier),
    ),
    InventoryCategory.HOPS: (
        "ID | name | stock (g) | type | alpha | use",
        lambda i: _join(
            i.id, i.name, _stock(i.inventory), i.type,
            f"{i.alpha:g}% AA" if i.alpha is not None else None, i.use,
        ),
    ),
    InventoryCategory.YEASTS: (
        "ID | name | stock | type | form | attenuation",
        lambda i: _join(
            i.id, i.name, _stock(i.inventory), i.type, i.form,
            f"{i.attenuation:g}% att." if i.attenuation is not None else None,
        ),
    ),
    InventoryCategory.MISCS: (
        "ID | name | stock (item unit) | type | use",
        lambda i: _join(i.id, i.name, _stock(i.inventory), i.type, i.use),
    ),
}


@brewfather_tool(
    name="list_inventory",
    description=(
        "Lists inventory items of one kind (fermentables, hops, miscs, yeasts), one line per "
        "item with its ID, name, stock and main properties. By default only items in stock "
        "(in_stock_only=true); set in_stock_only=false for all items, or negative_only=true "
        "for items with stock below zero. Optional name filter (case-insensitive part of the "
        "name), order_by (an item field such as name or inventory) and order_by_direction "
        "(asc or desc). Use get_*_detail for every property of one item."
    ),
)
async def list_inventory(
    kind: str,
    name: Optional[str] = None,
    in_stock_only: bool = True,
    negative_only: bool = False,
    order_by: Optional[str] = None,
    order_by_direction: Optional[str] = None,
) -> str:
    logger.info(f"received request to list {kind} inventory")
    category = parse_inventory_kind(kind)
    params = ListQueryParams()
    if negative_only:
        params.inventory_negative = True
    elif in_stock_only:
        params.inventory_exists = True
    _apply_ordering(params, order_by, order_by_direction)
    # With a stock filter the API returns items by stock, ascending: it ignores
    # order_by_direction and refuses order_by on other fields with 400 "Error getting
    # data" (checked 2026-12-09). So the order is made here; the list call reads
    # every page, so it is the same order.
    order_locally = bool(
        params.order_by and (params.inventory_exists or params.inventory_negative)
    )
    if order_locally:
        params.order_by = params.order_by_direction = None
    data = await brewfather_client.get_inventory_list(category, params)
    items = [i for i in data.root if _name_matches(i, name)]
    if order_locally:
        items = _ordered(items, order_by, descending=order_by_direction == "desc")
    header, line = INVENTORY_LINES[category]
    lines = [line(i) for i in items]
    if not lines:
        if negative_only:
            message = f"No {category} found with negative stock."
        elif in_stock_only:
            message = (
                f"No {category} found in stock. "
                "(set in_stock_only=false to include items with no stock)"
            )
        else:
            message = f"No {category} found."
        return message + _truncation_note(data)
    return "\n".join([header, *lines]) + _truncation_note(data)


INVENTORY_FIELD_NOTE = (
    "userNotes, substitutes and usedIn are text; bestBeforeDate and manufacturingDate are "
    "days as YYYY-MM-DD."
)


@brewfather_tool(
    name="create_inventory_item",
    description=(
        "Creates a new inventory item. kind is one of fermentables, hops, miscs, yeasts. "
        "fields holds optional item properties (metric units, for example alpha for hops, "
        "attenuation for yeasts); miscs need use (for example Boil or Primary). amount is the "
        "starting stock. " + INVENTORY_FIELD_NOTE +
        " A name that another item of the same kind already has is refused. Use "
        "set_inventory later to change stock."
    ),
)
async def create_inventory_item(
    kind: str,
    name: str,
    fields: Optional[dict] = None,
    amount: Optional[float] = None,
) -> str:
    logger.info(f"Tool: create_inventory_item called for {kind} {name!r}")
    category = parse_inventory_kind(kind)
    fields = dict(fields or {})
    problems: list[Problem] = [
        Problem(
            ErrorCode.CONFLICT,
            field=f"fields.{reserved}",
            got=fields.pop(reserved),
            expected=f"{reserved} only in the {parameter} parameter",
            fix=f"remove {reserved!r} from fields and use the {parameter} parameter",
        )
        for reserved, parameter in (("name", "name"), ("inventory", "amount"))
        if reserved in fields
    ]
    try:
        body = validate_inventory_fields(category, {"name": name, **fields})
    except BrewfatherError as error:
        problems.extend(error.problems)
        body = {}
    # Batches copy use from the inventory item, not from the recipe
    if category == InventoryCategory.MISCS and "use" not in fields:
        uses = sorted(INVENTORY_FIELDS[category]["use"])
        problems.append(
            Problem(
                ErrorCode.MISSING_FIELD,
                field="fields.use",
                expected=f"one of {', '.join(uses)}",
                fix="add use to fields: when the item is added to the beer",
            )
        )
    if amount is not None:
        if problem := number_problem("amount", amount, 0.0):
            problems.append(problem)
        body["inventory"] = amount
    if isinstance(name, str) and name.strip():
        if problem := await duplicate_name_problem(brewfather_client, category, name):
            problems.append(problem)
    raise_if_any(problems)
    response = await brewfather_client.create_inventory_item(category, body)
    new_id = created_id(response)
    return f"Created {category} item {name!r}" + (
        f" with ID {new_id}." if new_id else f". Response: {response}"
    )


@brewfather_tool(
    name="update_inventory_item",
    description=(
        "Updates properties of an inventory item (for example name, alpha, supplier). "
        "Only the given fields change; null clears a field where the API allows it "
        "(for example supplier, origin, beta). " + INVENTORY_FIELD_NOTE + " A new name "
        "that another item of the same kind already has is refused. This tool cannot "
        "change stock: use set_inventory for that."
    ),
)
async def update_inventory_item(kind: str, item_id: str, fields: dict) -> str:
    logger.info(f"Tool: update_inventory_item called for {kind} {item_id}")
    category = parse_inventory_kind(kind)
    fields = dict(fields)
    problems: list[Problem] = [
        Problem(
            ErrorCode.INVALID_FIELD,
            field=stock_field,
            got=fields.pop(stock_field),
            expected="no stock fields; this tool changes item properties only",
            fix=f'change stock with set_inventory(kind="{category}", item_id="{item_id}", ...)',
        )
        for stock_field in ("inventory", "inventory_adjust")
        if stock_field in fields
    ]
    body: dict[str, object] = {}
    if fields or not problems:
        try:
            body = validate_inventory_fields(category, fields)
        except BrewfatherError as error:
            problems.extend(error.problems)
    new_name = body.get("name")
    if isinstance(new_name, str):
        if problem := await duplicate_name_problem(brewfather_client, category, new_name, item_id):
            problems.append(problem)
    raise_if_any(problems)
    await brewfather_client.update_inventory(category, item_id, body)
    return f"Updated {category} item {item_id}: {sorted(body)}."


# Brewtracker endpoints - Enhanced brewing information
@brewfather_tool(
    name="get_batch_brewtracker",
    description="Get detailed brewing process guidance and timeline for a batch. " + FULL_DATA_NOTE,
)
async def get_batch_brewtracker(batch_id: str) -> str:
    """Get brewtracker status with step-by-step brewing guidance"""
    tracker = await brewfather_client.get_batch_brewtracker(batch_id)
    
    # Handle case where no brewtracker data exists
    if not tracker.name or not tracker.stages:
        text = f"No brewtracker data available for batch {batch_id}. This batch may not have brewing process tracking enabled.\n"
        return text + ("\n" + format_api_data(tracker.api_data) if tracker.api_data else "")
    
    formatted_response = f"""BREWING PROCESS TRACKER: {tracker.name}
{'='*60}

Status: {'ACTIVE' if tracker.active else 'INACTIVE'} | Stage {tracker.stage + 1} of {len(tracker.stages)}
Completed: {'Yes' if tracker.completed else 'No'} | Notifications: {'On' if tracker.notify else 'Off'}

"""
    
    for i, stage in enumerate(tracker.stages):
        status_icon = "🔄" if i == tracker.stage and tracker.active else "✅" if i < tracker.stage else "⏳"
        formatted_response += f"{status_icon} STAGE {i + 1}: {stage.name.upper()}\n"
        formatted_response += f"Duration: {stage.duration // 60} min | Current Step: {stage.step + 1}/{len(stage.steps)}\n"
        formatted_response += f"Position: {stage.position // 60} min {'(PAUSED)' if stage.paused else ''}\n\n"
        
        for j, step in enumerate(stage.steps):
            step_icon = "▶️" if i == tracker.stage and j == stage.step and tracker.active else "✅" if j < stage.step or i < tracker.stage else "⏸️"
            step_name = step.name if step.name else f"{step.type.title()} Step"
            formatted_response += f"  {step_icon} {step_name}"
            
            if step.time > 0:
                formatted_response += f" @ {step.time // 60} min"
            if step.value:
                formatted_response += f" ({step.value}°C)"
            formatted_response += "\n"
            
            if step.description:
                formatted_response += f"     📝 {step.description}\n"
            
            if step.tooltip and step.tooltip != step.description:
                formatted_response += f"     💡 {step.tooltip}\n"
                
            formatted_response += "\n"
        
        formatted_response += "\n"

    return formatted_response + format_api_data(tracker.api_data)



@brewfather_tool(
    name="get_batch_last_reading",
    description="Get the most recent sensor reading from brewing devices for a batch. " + FULL_DATA_NOTE,
)
async def get_batch_last_reading(batch_id: str) -> str:
    """Get last sensor reading with current brewing status"""
    reading = await brewfather_client.get_batch_last_reading(batch_id)

    reading_time = format_time(reading.time)
    
    formatted_response = f"""LATEST SENSOR READING
{'='*40}

Device: {reading.name} ({reading.device_type})
Reading Time: {reading_time}
Device ID: {reading.id}

MEASUREMENTS:
-------------"""
    
    if reading.temp is not None:
        formatted_response += f"\n🌡️  Temperature: {reading.temp}°C"
    
    if reading.sg is not None:
        formatted_response += f"\n🍺  Specific Gravity: {reading.sg:.4f}"
        
    if reading.battery is not None:
        battery_icon = "🔋" if reading.battery > 50 else "🪫" if reading.battery > 20 else "🚨"
        formatted_response += f"\n{battery_icon}  Battery: {reading.battery:.1f}%"
        
    if reading.rssi is not None:
        signal_icon = "📶" if reading.rssi > -50 else "📊" if reading.rssi > -70 else "📱"
        formatted_response += f"\n{signal_icon}  Signal: {reading.rssi:.1f} dBm"
        
    if reading.target_temp is not None:
        formatted_response += f"\n🎯  Target Temp: {reading.target_temp}°C"
        
    if reading.ph is not None:
        formatted_response += f"\n🧪  pH: {reading.ph}"
        
    if reading.pressure is not None:
        formatted_response += f"\n⚡  Pressure: {reading.pressure}"

    return formatted_response + "\n\n" + format_api_data(reading.api_data)



@brewfather_tool(
    name="get_batch_readings_curve",
    description=(
        "Shows how temperature and gravity changed over the whole batch (or a date range) as "
        "a fixed number of time buckets, each averaged across all devices. points is the "
        "number of buckets (1-100, default 24). since and until are optional days in "
        "YYYY-MM-DD format, in the same zone as the times in the output. Use it for a fermentation curve; use get_batch_readings_summary "
        "for the newest raw readings."
    ),
)
async def get_batch_readings_curve(
    batch_id: str,
    points: int = 24,
    since: Optional[str] = None,
    until: Optional[str] = None,
) -> str:
    logger.info(f"received request for readings curve: batch={batch_id} points={points}")
    problems = []
    if problem := number_problem("points", points, 1, 100):
        problems.append(problem)
    days: dict[str, int | None] = {}
    for field, value in (("since", since), ("until", until)):
        try:
            days[field] = parse_day(value, end_of_day=field == "until")
        except ValueError:
            problems.append(
                Problem(
                    ErrorCode.INVALID_FIELD,
                    field=field,
                    got=value,
                    expected="a day as YYYY-MM-DD",
                )
            )
    since_ms, until_ms = days.get("since"), days.get("until")
    if since_ms is not None and until_ms is not None and since_ms > until_ms:
        problems.append(
            Problem(
                ErrorCode.CONFLICT,
                field="since, until",
                got={"since": since, "until": until},
                expected="since on or before until",
                fix="swap the two days",
            )
        )
    raise_if_any(problems)
    readings = await brewfather_client.get_batch_readings(batch_id)
    buckets = downsample_readings(readings.root, points, since_ms, until_ms)
    if not buckets:
        return "No sensor readings found for this batch and date range."
    lines = [f"READINGS CURVE ({sum(b.count for b in buckets)} readings in {len(buckets)} buckets)"]
    for bucket in buckets:
        when = format_time(bucket.start_ms, seconds=False)
        line = f"{when}"
        if bucket.temp is not None:
            line += f" | {bucket.temp:.1f}°C"
        if bucket.target_temp is not None:
            line += f" (target {bucket.target_temp:.1f}°C)"
        if bucket.sg is not None:
            line += f" | SG {bucket.sg:.4f}"
        lines.append(line)
    return "\n".join(lines)


@brewfather_tool(
    name="get_batch_readings_summary",
    description="Get a summary of recent sensor readings for a batch (limited to avoid large responses)",
)
async def get_batch_readings_summary(batch_id: str, limit: int = 10) -> str:
    """Get summary of recent readings with trends"""
    require_number("limit", limit, 1, 100)
    readings = await brewfather_client.get_batch_readings(batch_id)
    
    if not readings.root:
        return "No sensor readings found for this batch."
    
    # Get the most recent readings (limited to avoid huge responses)
    recent_readings = readings.root[-limit:] if len(readings.root) > limit else readings.root

    formatted_response = f"""RECENT SENSOR READINGS SUMMARY
{'='*50}

Total readings available: {len(readings.root)}
Showing latest {len(recent_readings)} readings:

"""
    
    for reading in recent_readings:
        reading_time = format_time(reading.time, seconds=False)
        
        device_name = reading.name or reading.id or reading.type or "Unknown Device"
        line = f"{reading_time} | {device_name}"
        
        if reading.temp is not None:
            line += f" | {reading.temp:.1f}°C"
        if reading.sg is not None:
            line += f" | SG {reading.sg:.4f}"
        if reading.battery is not None:
            line += f" | {reading.battery:.0f}%"
            
        formatted_response += line + "\n"
    
    # Add trend analysis if we have enough data
    if len(recent_readings) >= 3:
        formatted_response += "\nTREND ANALYSIS:\n"
        first = recent_readings[0]
        last = recent_readings[-1]
        
        if first.temp is not None and last.temp is not None:
            temp_change = last.temp - first.temp
            temp_trend = "↗️ Rising" if temp_change > 0.5 else "↘️ Falling" if temp_change < -0.5 else "➡️ Stable"
            formatted_response += f"Temperature: {temp_trend} ({temp_change:+.1f}°C)\n"
            
        if first.sg is not None and last.sg is not None:
            sg_change = last.sg - first.sg
            sg_trend = "↗️ Rising" if sg_change > 0.002 else "↘️ Falling" if sg_change < -0.002 else "➡️ Stable"
            formatted_response += f"Specific Gravity: {sg_trend} ({sg_change:+.4f})\n"
    
    return formatted_response



