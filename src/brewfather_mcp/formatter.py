"""Shared recipe formatting utilities."""

import json

from brewfather_mcp.types import RecipeDetail
from brewfather_mcp.types.base import EquipmentProfile
from brewfather_mcp.utils import format_day, format_day_or_time, format_time

# Fields that hold a time as epoch milliseconds. Fields named *Date hold a day.
# The key decides, not the size of the number: yeast cell counts are as large.
TIME_FIELDS = {"_timestamp_ms", "actualTime", "notifyTime", "time", "timestamp"}

# (label, key, unit) of the equipment values shown in the recipe summary
EQUIPMENT_LINES = [
    ("Batch Size", "batchSize", "L"),
    ("Fermenter Volume", "fermenterVolume", "L"),
    ("Boil Size", "boilSize", "L"),
    ("Post-Boil Kettle Volume", "postBoilKettleVol", "L"),
    ("Bottling Volume", "bottlingVolume", "L"),
    ("Boil Time", "boilTime", "min"),
    ("Boil-Off", "boilOffPerHr", "L/h"),
    ("Mash Tun Dead Space", "mashTunDeadSpace", "L"),
    ("Mash Tun Loss", "mashTunLoss", "L"),
    ("Trub/Chiller Loss", "trubChillerLoss", "L"),
    ("Fermenter Loss", "fermenterLoss", "L"),
    ("Brewhouse Efficiency", "efficiency", "%"),
    ("Efficiency Type", "efficiencyType", ""),
    ("Mash Efficiency", "mashEfficiency", "%"),
    ("Water/Grain Ratio", "waterGrainRatio", "L/kg"),
    ("Grain Absorption", "grainAbsorptionRate", "L/kg"),
    ("Mash Water Max", "mashWaterMax", "L"),
    ("Hopstand Temperature", "hopstandTemperature", "°C"),
]


def _time_note(key: str, value: int | float) -> str:
    if key.endswith("Date") and abs(value) > 1e11:
        return f" ({format_day_or_time(value)})"
    if key in TIME_FIELDS and abs(value) > 1e11:
        return f" ({format_time(value)})"
    if key == "_seconds" and abs(value) > 1e9:
        return f" ({format_time(value)})"
    return ""


def _scalar(key: str, value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        plain = value and value == value.strip() and "\n" not in value
        return value if plain else json.dumps(value, ensure_ascii=False)
    if isinstance(value, (int, float)):
        return f"{value}{_time_note(key, value)}"
    return json.dumps(value, ensure_ascii=False)  # empty containers, lists of plain values


def _render(key: str, value: object, indent: int, lines: list[str]) -> None:
    pad = " " * indent
    if isinstance(value, dict) and value:
        lines.append(f"{pad}{key}:")
        for child_key, child in value.items():
            _render(child_key, child, indent + 2, lines)
    elif isinstance(value, list) and any(isinstance(x, (dict, list)) for x in value):
        lines.append(f"{pad}{key}:")
        for i, child in enumerate(value):
            _render(f"[{i}]", child, indent + 2, lines)
    else:
        lines.append(f"{pad}{key}: {_scalar(key, value)}")


def format_api_data(data: dict, title: str = "ALL API FIELDS") -> str:
    """Every field of an API response, as indented `key: value` lines.

    Nothing is left out. List items show as [index], like the field paths in errors.
    Times keep the API value and add the local time in brackets.
    """
    lines = [title, "-" * len(title)]
    for key, value in data.items():
        _render(key, value, 0, lines)
    return "\n".join(lines) + "\n"


def _format_equipment(equipment: EquipmentProfile | None) -> str:
    if equipment is None:
        return "Name: N/A\n"
    values = equipment.model_dump(by_alias=True)
    text = f"Name: {equipment.name or 'N/A'}\n"
    for label, key, unit in EQUIPMENT_LINES:
        value = values.get(key)
        if value is None:
            continue
        if isinstance(value, float):
            value = int(value) if value.is_integer() else round(value, 2)
        text += f"{label}: {value}{' ' + unit if unit and unit != '%' else unit}\n"
    return text


def _format_hop(hop) -> str:
    line = f"{hop.name}: {hop.amount}g ({hop.alpha}% AA) - {hop.use}"
    if hop.time is not None:
        unit = "days" if hop.time_unit in ("day", "days") or hop.use == "Dry Hop" else "min"
        line += f" for {hop.time} {unit}"
    if hop.day is not None:
        line += f", added on fermentation day {hop.day}"
    if hop.temp is not None:
        line += f" @ {hop.temp}°C"
    return line + "\n"

def format_recipe_details(recipe: RecipeDetail, section_title: str = "RECIPE DETAILS") -> str:
    """Format recipe details into a comprehensive string representation.
    
    Args:
        recipe: The RecipeDetail object to format
        section_title: Optional title for the section (used in batch output)
    
    Returns:
        Formatted string with complete recipe information
    """
    # Basic recipe info
    created_date = "N/A"
    last_modified = "N/A"
    if recipe.created:
        created_date = format_time(recipe.created.to_datetime())
    if recipe.timestamp:
        last_modified = format_time(recipe.timestamp.to_datetime())
    
    formatted_response = f"""Recipe: {recipe.name}
Author: {recipe.author or 'N/A'}
Type: {recipe.type or 'N/A'}
Created: {created_date}
Last Modified: {last_modified}
Public: {recipe.public if recipe.public is not None else 'N/A'}
Tags: {', '.join(recipe.tags) if recipe.tags else 'None'}

Style Information:
-----------------
Name: {(recipe.style and recipe.style.name) or 'N/A'}
Category: {(recipe.style and recipe.style.category) or 'N/A'}
Type: {(recipe.style and recipe.style.type) or 'N/A'}
Style Guide: {(recipe.style and recipe.style.style_guide) or 'N/A'}
Conformity: {'Yes' if recipe.style_conformity else 'No'}

Specifications:
--------------
Batch Size: {recipe.batch_size or 'N/A'}L
Boil Size: {recipe.boil_size or 'N/A'}L
Boil Time: {recipe.boil_time or 'N/A'} minutes
Brewhouse Efficiency: {recipe.efficiency or 'N/A'}%
Mash Efficiency: {recipe.mash_efficiency or 'N/A'}%
Original Gravity: {recipe.og or 'N/A'} ({recipe.og_plato or 'N/A'}°P)
Final Gravity: {recipe.fg or 'N/A'}
IBU: {recipe.ibu or 'N/A'} (Formula: {recipe.ibu_formula or 'N/A'})
Color: {recipe.color or 'N/A'} SRM
ABV: {recipe.abv or 'N/A'}%
Attenuation: {recipe.attenuation or 'N/A'}%
BU:GU Ratio: {recipe.bu_gu_ratio or 'N/A'}
Carbonation: {recipe.carbonation or 'N/A'} volumes
Pre-Boil Gravity: {recipe.pre_boil_gravity or 'N/A'}
Post-Boil Gravity: {recipe.post_boil_gravity or 'N/A'}

Process Details:
---------------
FG Formula: {recipe.fg_formula or 'N/A'}
Primary Temp: {recipe.primary_temp or 'N/A'}°C
First Wort Gravity: {recipe.first_wort_gravity or 'N/A'}
Diastatic Power: {recipe.diasmatic_power or 'N/A'}
Hopstand Temp: {recipe.avg_weighted_hopstand_temp or 'N/A'}°C
Dry Hop Rate: {recipe.sum_dry_hop_per_liter or 'N/A'}g/L

Ingredient Totals:
-----------------
Total Fermentables: {recipe.fermentables_total_amount or 'N/A'}kg
Total Hops: {recipe.hops_total_amount or 'N/A'}g

Equipment Profile:
----------------
{_format_equipment(recipe.equipment)}
Fermentables:
------------
"""
    for ferm in recipe.fermentables:
        formatted_response += f"{ferm.name}: {ferm.amount}kg ({ferm.percentage or 'N/A'}%) - {ferm.type}\n"

    formatted_response += "\nHops Schedule:\n-------------\n"
    for hop in recipe.hops:
        formatted_response += _format_hop(hop)

    formatted_response += "\nYeast:\n------\n"
    for yeast in recipe.yeasts:
        formatted_response += f"{yeast.name} ({yeast.laboratory or 'N/A'}) - {yeast.amount} {yeast.unit or 'pkg'}\n"
        formatted_response += f"Form: {yeast.form or 'N/A'}, Attenuation: {yeast.attenuation}%\n"

    if recipe.miscs:
        formatted_response += "\nMiscellaneous:\n-------------\n"
        for misc in recipe.miscs:
            formatted_response += f"{misc.name}: {misc.amount} {misc.unit or 'g'}"
            if misc.use:
                formatted_response += f" - {misc.use}"
            if misc.time is not None:
                formatted_response += f" @ {misc.time} {'days' if misc.time_is_days else 'min'}"
            formatted_response += "\n"

    # Add boil steps if available
    if recipe.boil_steps:
        formatted_response += "\nBoil Schedule:\n-------------\n"
        for step in recipe.boil_steps:
            formatted_response += f"@ {step.time} min: {step.name}\n"
    
    # Add mash profile if available
    if recipe.mash:
        formatted_response += "\nMash Profile:\n------------\n"
        formatted_response += f"Name: {recipe.mash.name or 'N/A'}\n"
        for i, step in enumerate(recipe.mash.steps, 1):
            formatted_response += f"Step {i}: {step.type} - {step.step_temp}°C for {step.step_time} min"
            if step.ramp_time:
                formatted_response += f" (ramp: {step.ramp_time} min)"
            formatted_response += "\n"
    
    if recipe.water:
        formatted_response += "\nWater Profile:\n-------------\n"
        formatted_response += f"Source Water: {recipe.water.source.name if recipe.water.source else 'N/A'}\n"
        formatted_response += f"Mash pH: {recipe.water.mash_ph or 'N/A'}\n"
        if recipe.water.acid_ph_adjustment:
            formatted_response += f"Acid pH Adjustment: {recipe.water.acid_ph_adjustment}\n"
        
        formatted_response += "\nSource Profile (mg/L):\n"
        sp = recipe.water.source
        formatted_response += f"Ca: {sp.calcium} Mg: {sp.magnesium} Na: {sp.sodium} "
        formatted_response += f"Cl: {sp.chloride} SO4: {sp.sulfate} HCO3: {sp.bicarbonate}\n"
        
        formatted_response += "\nTarget Profile (mg/L):\n"
        wp = recipe.water.total
        formatted_response += f"Ca: {wp.calcium} Mg: {wp.magnesium} Na: {wp.sodium} "
        formatted_response += f"Cl: {wp.chloride} SO4: {wp.sulfate} HCO3: {wp.bicarbonate}\n"
        
        # Add water adjustments
        ma = recipe.water.mash_adjustments
        if any([ma.calcium_chloride, ma.calcium_sulfate, ma.magnesium_sulfate, ma.sodium_chloride, ma.sodium_bicarbonate]):
            formatted_response += "\nMash Adjustments (g):\n"
            if ma.calcium_chloride: formatted_response += f"CaCl2: {ma.calcium_chloride}g\n"
            if ma.calcium_sulfate: formatted_response += f"CaSO4: {ma.calcium_sulfate}g\n"
            if ma.magnesium_sulfate: formatted_response += f"MgSO4: {ma.magnesium_sulfate}g\n"
            if ma.sodium_chloride: formatted_response += f"NaCl: {ma.sodium_chloride}g\n"
            if ma.sodium_bicarbonate: formatted_response += f"NaHCO3: {ma.sodium_bicarbonate}g\n"

    if recipe.fermentation:
        formatted_response += "\nFermentation Schedule:\n--------------------\n"
        formatted_response += f"Profile: {recipe.fermentation.name or 'N/A'}\n"
        for i, step in enumerate(recipe.fermentation.steps, 1):
            formatted_response += f"Step {i}: {step.type} - {step.step_temp}°C for {step.step_time} days"
            if hasattr(step, 'actual_time') and step.actual_time:
                actual_date = format_day(step.actual_time)
                formatted_response += f" (started: {actual_date})"
            formatted_response += "\n"

    if recipe.notes:
        formatted_response += f"\nNotes:\n------\n{recipe.notes}\n"
        
    # Add efficiency calculations if available
    if recipe.rb_ratio:
        formatted_response += f"\nAdvanced Calculations:\n---------------------\n"
        formatted_response += f"RB Ratio: {recipe.rb_ratio}\n"
        if recipe.total_gravity:
            formatted_response += f"Total Gravity: {recipe.total_gravity}\n"
        if recipe.extra_gravity:
            formatted_response += f"Extra Gravity: {recipe.extra_gravity}\n"
    
    # Add version and metadata
    formatted_response += f"\nMetadata:\n---------\n"
    formatted_response += f"Recipe ID: {recipe.id}\n"
    formatted_response += f"Version: {recipe.version or 'N/A'}\n"
    formatted_response += f"Revision: {recipe.rev or 'N/A'}\n"
    if recipe.search_tags:
        formatted_response += f"Search Tags: {', '.join(recipe.search_tags)}\n"
    
    return formatted_response