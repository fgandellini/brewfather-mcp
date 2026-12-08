"""Validation of data sent to the Brewfather API.

The API silently accepts and stores unknown fields, so every write is checked here
first. Each validator collects every problem of one payload and raises a single
BrewfatherError, so the caller can fix everything in one retry. No HTTP calls here:
checks that read the account are in consistency.py.
"""

import difflib
import math

from brewfather_mcp.errors import UNSET, BrewfatherError, ErrorCode, Problem
from brewfather_mcp.readings import parse_day
from brewfather_mcp.types.batch import BatchStatus
from brewfather_mcp.types.inventory import InventoryCategory

SG_RANGE = (0.1, 1.9)
VOLUME_RANGE = (0.0, None)

BATCH_UPDATE_RANGES: dict[str, tuple[float | None, float | None]] = {
    "measuredMashPh": (0.0, 14.0),
    "measuredBoilSize": VOLUME_RANGE,
    "measuredFirstWortGravity": SG_RANGE,
    "measuredPreBoilGravity": SG_RANGE,
    "measuredPostBoilGravity": SG_RANGE,
    "measuredKettleSize": VOLUME_RANGE,
    "measuredOg": SG_RANGE,
    "measuredFermenterTopUp": VOLUME_RANGE,
    "measuredBatchSize": VOLUME_RANGE,
    "measuredFg": SG_RANGE,
    "measuredBottlingSize": VOLUME_RANGE,
    "carbonationTemp": (-50.0, 100.0),
}


def _range_text(minimum: float | None, maximum: float | None) -> str:
    if minimum is not None and maximum is not None:
        return f"a number from {minimum:g} to {maximum:g}"
    if minimum is not None:
        return f"a number of at least {minimum:g}"
    return f"a number of at most {maximum:g}"


def number_problem(
    field: str,
    value: object,
    minimum: float | None = None,
    maximum: float | None = None,
) -> Problem | None:
    """Return the problem with a numeric value, or None when it is a valid number in range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="a number")
    if not math.isfinite(value):
        return Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="a finite number")
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        return Problem(
            ErrorCode.OUT_OF_RANGE, field=field, got=value, expected=_range_text(minimum, maximum)
        )
    return None


def require_number(
    name: str,
    value: object,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    """Return value as a float, or raise BrewfatherError if it is not a valid number in range."""
    if problem := number_problem(name, value, minimum, maximum):
        raise BrewfatherError(problem)
    return float(value)  # type: ignore[arg-type]


def raise_if_any(problems: list[Problem]) -> None:
    if problems:
        raise BrewfatherError(problems)


def _unknown_field(field: str, name: str, allowed: list[str], what: str) -> Problem:
    close = difflib.get_close_matches(name, allowed, n=1, cutoff=0.6)
    fix = f"remove {name!r}" + (f", or use {close[0]!r} if that is what you meant" if close else "")
    return Problem(
        ErrorCode.UNKNOWN_FIELD,
        field=field,
        got=name,
        expected=f"one of the writable {what} fields: {', '.join(allowed)}",
        fix=fix,
    )


def parse_inventory_kind(kind: str) -> InventoryCategory:
    """Convert a user-supplied inventory kind (hops, fermentables, ...) to its category."""
    try:
        return InventoryCategory(kind)
    except ValueError:
        valid = [c.value for c in InventoryCategory]
        raise BrewfatherError(
            Problem(
                ErrorCode.INVALID_FIELD,
                field="kind",
                got=kind,
                expected=f"one of {', '.join(valid)}",
            )
        ) from None


def validate_batch_update(
    values: dict[str, object], clear_fields: list[str] | None = None
) -> dict[str, object]:
    """Build a validated PATCH body for a batch. Fields in clear_fields are sent as null."""
    clear_fields = clear_fields or []
    allowed = sorted({"status", *BATCH_UPDATE_RANGES})
    problems: list[Problem] = []
    body: dict[str, object] = {}

    for name, value in values.items():
        if name == "status":
            valid = [s.value for s in BatchStatus]
            if value not in valid:
                problems.append(
                    Problem(
                        ErrorCode.INVALID_FIELD,
                        field="status",
                        got=value,
                        expected=f"one of {', '.join(valid)}",
                    )
                )
            body[name] = value
        elif name not in BATCH_UPDATE_RANGES:
            problems.append(_unknown_field(name, name, allowed, "batch"))
        elif problem := number_problem(name, value, *BATCH_UPDATE_RANGES[name]):
            problems.append(problem)
        else:
            body[name] = float(value)  # type: ignore[arg-type]

    for index, name in enumerate(clear_fields):
        field = f"clear_fields[{index}]"
        if name == "status":
            problems.append(
                Problem(
                    ErrorCode.INVALID_FIELD,
                    field=field,
                    got=name,
                    expected="a measured value; status cannot be cleared",
                    fix="remove 'status' from clear_fields, or set a status instead",
                )
            )
        elif name not in BATCH_UPDATE_RANGES:
            problems.append(_unknown_field(field, name, sorted(BATCH_UPDATE_RANGES), "clearable batch"))
        elif name in body:
            problems.append(
                Problem(
                    ErrorCode.CONFLICT,
                    field=name,
                    got=f"set to {body[name]} and listed in clear_fields",
                    expected="either a new value or clear_fields, not both",
                    fix=f"remove {name} from clear_fields to set it, or leave out the value to clear it",
                )
            )
        else:
            body[name] = None

    if not values and not clear_fields:
        problems.append(
            Problem(
                ErrorCode.MISSING_FIELD,
                expected="at least one value to change, or clear_fields",
                fix=f"give one or more of: {', '.join(allowed)}",
            )
        )
    raise_if_any(problems)
    return body


# --- Inventory items -------------------------------------------------------
# Field names and enum values come from https://docs.brewfather.app/api/types.md
# and https://docs.brewfather.app/api/enums.md. Stock is not writable here (use
# `inventory`/`inventory_adjust` through set_inventory), and neither are the
# recipe-only quantities (amount, percentage, ibu) or server-managed fields.
# The fields in _EXTRA_FIELDS are not documented, but Brewfather's own items return
# them (checked live on 2026-12-07, see docs/api-coverage.md).

_STR = "str"
_NUM = "num"
_BOOL = "bool"
_OBJ = "obj"
_DATE = "date"  # given as YYYY-MM-DD, sent as local midnight in milliseconds

_TIME_UNITS = {"min", "day", "days"}
_ADDITION_USES = {
    "Boil", "Mash", "Steep", "Primary", "Secondary", "Bottling", "Sparge", "Flameout",
}

GRAIN_CATEGORIES = {
    "Base", "Base (Pilsner)", "Base (Wheat)", "Base (Munich)", "Base (Vienna)",
    "Base (Maris Otter)", "Base (6-Row)", "Crystal/Caramel", "Roasted", "Acidulated",
    "Other", "Ignore",
}

_COMMON_EXTRA = {"userNotes": _STR, "bestBeforeDate": _DATE, "manufacturingDate": _DATE}

INVENTORY_FIELDS: dict[InventoryCategory, dict[str, object]] = {
    InventoryCategory.FERMENTABLES: {
        "name": _STR,
        "type": {"Grain", "Sugar", "Liquid Extract", "Dry Extract", "Adjunct", "Other"},
        "grainCategory": GRAIN_CATEGORIES,
        "color": _NUM,
        "lovibond": _NUM,
        "use": _ADDITION_USES,
        "time": _NUM,
        "timeUnit": _TIME_UNITS,
        "origin": _STR,
        "supplier": _STR,
        "potential": _NUM,
        "moisture": _NUM,
        "diastaticPower": _NUM,
        "protein": _NUM,
        "attenuation": _NUM,
        "notFermentable": _BOOL,
        "costPerAmount": _NUM,
        "notes": _STR,
        "hidden": _BOOL,
        **_COMMON_EXTRA,
        "substitutes": _STR,
        "usedIn": _STR,
        "acid": _NUM,
        "cgdb": _NUM,
        "coarseFineDiff": _NUM,
        "fan": _NUM,
        "fgdb": _NUM,
        "friability": _NUM,
        "maxInBatch": _NUM,
    },
    InventoryCategory.HOPS: {
        "name": _STR,
        "alpha": _NUM,
        "use": {"Boil", "Dry Hop", "Mash", "First Wort", "Aroma"},
        "time": _NUM,
        "timeUnit": _TIME_UNITS,
        "type": {"Pellet", "Whole", "Cryo", "Plug", "ISOExtract", "CO2Extract"},
        "beta": _NUM,
        "hsi": _NUM,
        "origin": _STR,
        "usage": {"Aroma", "Bittering", "Both"},
        "temp": _NUM,
        "year": _NUM,
        "oil": _NUM,
        "myrcene": _NUM,
        "humulene": _NUM,
        "caryophyllene": _NUM,
        "farnesene": _NUM,
        "geraniol": _NUM,
        "linalool": _NUM,
        "aroma": _OBJ,
        "costPerAmount": _NUM,
        "notes": _STR,
        "hidden": _BOOL,
        **_COMMON_EXTRA,
        "substitutes": _STR,
        "usedIn": _STR,
        "cohumulone": _NUM,
    },
    InventoryCategory.YEASTS: {
        "name": _STR,
        "type": {"Ale", "Lager", "Hybrid", "Wheat", "Wine", "Champagne", "Other"},
        "form": {"Dry", "Liquid", "Slant", "Culture", "Slurry"},
        "unit": {"g", "ml", "pkg", "billion cells", "oz"},
        "laboratory": _STR,
        "productId": _STR,
        "flocculation": {"Low", "Medium-Low", "Medium", "Medium-High", "High", "Very High"},
        "attenuation": _NUM,
        "minAttenuation": _NUM,
        "maxAttenuation": _NUM,
        "minTemp": _NUM,
        "maxTemp": _NUM,
        "maxAbv": _NUM,
        "notes": _STR,
        "bestFor": _STR,
        "starter": _BOOL,
        "starterSize": _NUM,
        "costPerAmount": _NUM,
        "hidden": _BOOL,
        **_COMMON_EXTRA,
        "description": _STR,
        "fermentsAll": _BOOL,
    },
    InventoryCategory.MISCS: {
        "name": _STR,
        "type": {"Spice", "Fining", "Water Agent", "Herb", "Flavor", "Other"},
        "use": _ADDITION_USES,
        "time": _NUM,
        "timeUnit": _TIME_UNITS,
        "unit": {
            "g", "mg", "kg", "oz", "lb", "ml", "l", "tsp", "tbsp", "cup", "pkg",
            "items", "drops", "pt", "qt", "gal",
        },
        "amountPerL": _NUM,
        "concentration": _NUM,
        "waterAdjustment": _BOOL,
        "costPerAmount": _NUM,
        "notes": _STR,
        "hidden": _BOOL,
        **_COMMON_EXTRA,
        "substitutes": _STR,
        "useFor": _STR,
    },
}


_NULLABLE_EXTRA = {"bestBeforeDate", "manufacturingDate"}

# Fields the docs type as nullable ("...|null"), plus the undocumented dates and lab
# values that are null on Brewfather's own items; only these may be cleared with None.
NULLABLE_INVENTORY_FIELDS: dict[InventoryCategory, set[str]] = {
    InventoryCategory.FERMENTABLES: {
        "attenuation", "costPerAmount", "diastaticPower", "grainCategory", "moisture",
        "notFermentable", "potential", "protein", "supplier", "timeUnit", "use",
        "acid", "cgdb", "coarseFineDiff", "fan", "fgdb", "friability", "maxInBatch",
        *_NULLABLE_EXTRA,
    },
    InventoryCategory.HOPS: {
        "beta", "caryophyllene", "costPerAmount", "farnesene", "geraniol", "hsi",
        "humulene", "linalool", "myrcene", "oil", "origin", "temp", "time", "timeUnit",
        "usage", "year", "cohumulone", *_NULLABLE_EXTRA,
    },
    InventoryCategory.YEASTS: {
        "attenuation", "costPerAmount", "flocculation", "laboratory", "maxAbv",
        "maxAttenuation", "maxTemp", "minAttenuation", "minTemp", "notes", "productId",
        "starter", "starterSize", *_NULLABLE_EXTRA,
    },
    InventoryCategory.MISCS: {
        "amountPerL", "concentration", "costPerAmount", "timeUnit", *_NULLABLE_EXTRA,
    },
}


def _value_problem(field: str, name: str, rule: object, value: object) -> Problem | None:
    """Check one non-null value against its rule (type, enum or numeric range)."""
    if rule == _STR:
        if not isinstance(value, str) or (name == "name" and not value.strip()):
            expected = "non-empty text" if name == "name" else "text"
            return Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected=expected)
    elif rule == _NUM:
        return number_problem(field, value)
    elif rule == _BOOL:
        if not isinstance(value, bool):
            return Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="true or false")
    elif rule == _OBJ:
        if not isinstance(value, dict):
            return Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="an object")
    elif rule == _DATE:
        try:
            if not isinstance(value, str):
                raise ValueError
            parse_day(value)
        except ValueError:
            return Problem(
                ErrorCode.INVALID_FIELD,
                field=field,
                got=value,
                expected="a day as YYYY-MM-DD",
                fix='send the day as text, for example "2027-03-31"',
            )
    elif isinstance(rule, tuple):
        return number_problem(field, value, *rule)
    elif not isinstance(value, str) or value not in rule:  # type: ignore[operator]
        return Problem(
            ErrorCode.INVALID_FIELD,
            field=field,
            got=value,
            expected=f"one of {', '.join(sorted(rule))}",  # type: ignore[call-overload]
        )
    return None


def validate_inventory_fields(
    category: InventoryCategory, fields: dict[str, object]
) -> dict[str, object]:
    """Validate the fields of an inventory item create or partial update.

    None clears a field, and is only allowed for fields that are nullable. Days
    (bestBeforeDate, manufacturingDate) are converted to milliseconds.
    """
    spec = INVENTORY_FIELDS[category]
    if not fields:
        raise BrewfatherError(
            Problem(
                ErrorCode.MISSING_FIELD,
                field="fields",
                got={},
                expected="at least one field to change",
            )
        )

    problems: list[Problem] = []
    body: dict[str, object] = {}
    for name, value in fields.items():
        if name not in spec:
            problems.append(_unknown_field(name, name, sorted(spec), category.value))
        elif value is None:
            if name in NULLABLE_INVENTORY_FIELDS[category]:
                body[name] = None
            else:
                problems.append(
                    Problem(
                        ErrorCode.INVALID_FIELD,
                        field=name,
                        got=None,
                        expected=f"a value; {name} cannot be cleared for {category}",
                        fix="send a value" + (" or an empty string" if spec[name] == _STR else ""),
                    )
                )
        elif problem := _value_problem(name, name, spec[name], value):
            problems.append(problem)
        else:
            body[name] = parse_day(value) if spec[name] == _DATE else value  # type: ignore[arg-type]
    raise_if_any(problems)
    return body


# --- Recipes -----------------------------------------------------------------
# Writable top-level recipe fields (https://docs.brewfather.app/api/types.md). Calculated
# values (og, fg, abv, ibu, color, totals, data) and server-managed fields are left out:
# the API ignores them, so accepting them would only hide mistakes.

RECIPE_TYPES = {"Extract", "Partial Mash", "All Grain"}
IBU_FORMULAS = {"tinseth", "tinseth*", "rager", "garetz", "noonan"}
INGREDIENT_ARRAYS = ("fermentables", "hops", "miscs", "yeasts")

RECIPE_FIELDS: dict[str, object] = {
    "name": _STR,
    "author": _STR,
    "type": RECIPE_TYPES,
    "teaser": _STR,
    "img_url": _STR,
    "hidden": _BOOL,
    "style": _OBJ,
    "styleConformity": _BOOL,
    "batchSize": (0.5, None),
    "boilSize": (0.0, None),
    "boilTime": (0.0, None),
    "efficiency": (35.0, 100.0),
    "mashEfficiency": (0.0, 100.0),
    "fermentables": "list",
    "hops": "list",
    "miscs": "list",
    "yeasts": "list",
    "ibuFormula": IBU_FORMULAS,
    "carbonation": (0.0, 5.0),
    "carbonationTemp": _NUM,
    "equipment": _OBJ,
    "mash": _OBJ,
    "fermentation": _OBJ,
    "water": _OBJ,
    "notes": _STR,
    "tags": "list",
    "searchTags": "text list",  # the tags that the app shows (checked 2026-12-08)
    "nutrition": _OBJ,
    "path": _STR,
}

# Recipe Object fields that Brewfather calculates or manages.
CALCULATED_RECIPE_FIELDS = {
    "fermentablesTotalAmount", "hopsTotalAmount", "og", "fg", "fgEstimated", "attenuation",
    "preBoilGravity", "postBoilGravity", "firstWortGravity", "color", "ibu", "buGuRatio",
    "rbRatio", "abv", "primingSugarEquiv", "data", "diastaticPower", "createdAt", "updatedAt",
    "ogPlato", "extraGravity", "totalGravity", "yeastToleranceExceededBy", "fermentableIbu",
    "avgWeightedHopstandTemp", "sumDryHopPerLiter", "sumAromaHopPerLiter", "styleAbv",
    "styleOg", "styleFg", "styleColor", "styleIbu", "styleBuGu", "carbonationStyle",
    "primaryTemp", "updatedBy",
}

# Optional top-level recipe fields (nullable in the docs); only these may be cleared with
# None. Text fields can still be cleared with an empty string.
NULLABLE_RECIPE_FIELDS = {"author", "style", "styleConformity"}

# Ranges for ingredient values inside a recipe; other known keys use INVENTORY_FIELDS.
_INGREDIENT_RANGES: dict[str, tuple[float | None, float | None]] = {
    "alpha": (0.0, 100.0),
    "time": (0.0, None),
}

_INGREDIENT_UNITS = {
    "fermentables": "kg",
    "hops": "grams",
    "miscs": "the item's unit",
    "yeasts": "the item's unit (usually packages)",
}


def ingredient_problems(kind: str, items: list[dict]) -> list[Problem]:
    """Check the values of the ingredients in one recipe list.

    Only keys that the MCP knows are checked; ingredient objects also carry copies of
    inventory fields (actualTime, percentage, ...) that Brewfather manages.
    """
    spec = INVENTORY_FIELDS[InventoryCategory(kind)]
    problems: list[Problem] = []
    for index, item in enumerate(items):
        path = f"{kind}[{index}]"
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append(
                Problem(
                    ErrorCode.MISSING_FIELD,
                    field=f"{path}.name",
                    got=name,
                    expected="the ingredient name (the same as its inventory item)",
                )
            )
        if "amount" not in item or item["amount"] is None:
            problems.append(
                Problem(
                    ErrorCode.MISSING_FIELD,
                    field=f"{path}.amount",
                    expected=f"the amount in {_INGREDIENT_UNITS[kind]}, more than 0",
                )
            )
        elif problem := number_problem(f"{path}.amount", item["amount"], 0.0):
            problems.append(problem)
        elif item["amount"] == 0:
            problems.append(
                Problem(
                    ErrorCode.OUT_OF_RANGE,
                    field=f"{path}.amount",
                    got=0,
                    expected="more than 0",
                    fix="remove the ingredient from the list, or give its amount",
                )
            )
        for key, value in item.items():
            # Brewfather itself stores "" for an unset value (seen on `use` in real recipes).
            if value is None or value == "" or key in ("name", "amount"):
                continue
            field = f"{path}.{key}"
            if key in _INGREDIENT_RANGES:
                problem = number_problem(field, value, *_INGREDIENT_RANGES[key])
            elif key in spec and spec[key] != _DATE:
                problem = _value_problem(field, key, spec[key], value)
            else:
                continue
            if problem:
                problems.append(problem)
    return problems


def validate_recipe_payload(
    data: dict[str, object], *, creating: bool
) -> dict[str, object]:
    """Validate the body of a recipe create (POST) or update (PATCH)."""
    problems: list[Problem] = []
    allowed = sorted(RECIPE_FIELDS)

    if creating:
        name = data.get("name", UNSET)
        if not isinstance(name, str) or not name.strip():
            problems.append(
                Problem(
                    ErrorCode.MISSING_FIELD,
                    field="name",
                    got=name,
                    expected="a non-empty recipe name",
                )
            )
    if not data:
        problems.append(
            Problem(ErrorCode.MISSING_FIELD, field="fields", got={}, expected="at least one field")
        )

    for field, value in data.items():
        if field not in RECIPE_FIELDS:
            if field.startswith("_") or field in CALCULATED_RECIPE_FIELDS:
                problems.append(
                    Problem(
                        ErrorCode.UNKNOWN_FIELD,
                        field=field,
                        got=field,
                        expected="a writable recipe field",
                        fix=f"remove {field!r}: Brewfather calculates or manages it",
                    )
                )
            else:
                problems.append(_unknown_field(field, field, allowed, "recipe"))
            continue
        if field == "name" and creating:
            continue  # checked above
        rule = RECIPE_FIELDS[field]
        if value is None:
            if field == "name":
                problems.append(
                    Problem(
                        ErrorCode.INVALID_FIELD,
                        field="name",
                        got=None,
                        expected="a non-empty recipe name; the name cannot be cleared",
                    )
                )
            elif field in INGREDIENT_ARRAYS and not creating:
                problems.append(_erase_problem(field, None))
            elif field not in NULLABLE_RECIPE_FIELDS:
                problems.append(
                    Problem(
                        ErrorCode.INVALID_FIELD,
                        field=field,
                        got=None,
                        expected=f"a value; only {', '.join(sorted(NULLABLE_RECIPE_FIELDS))} accept null",
                        fix="send an empty string to clear a text field, or leave the field out",
                    )
                )
            continue
        if rule == "text list":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                problems.append(
                    Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="a list of texts")
                )
            continue
        if rule == "list":
            if not isinstance(value, list):
                problems.append(
                    Problem(ErrorCode.INVALID_FIELD, field=field, got=value, expected="a list of objects")
                )
                continue
            bad = [i for i, item in enumerate(value) if not isinstance(item, dict)]
            for index in bad:
                problems.append(
                    Problem(
                        ErrorCode.INVALID_FIELD,
                        field=f"{field}[{index}]",
                        got=value[index],
                        expected="an object",
                    )
                )
            if field in INGREDIENT_ARRAYS:
                if not value and not creating:
                    problems.append(_erase_problem(field, []))
                elif not bad:
                    problems.extend(ingredient_problems(field, value))
        elif problem := _value_problem(field, field, rule, value):
            problems.append(problem)

    raise_if_any(problems)
    return dict(data)


def _erase_problem(field: str, got: object) -> Problem:
    return Problem(
        ErrorCode.INVALID_FIELD,
        field=field,
        got=got,
        expected=f"the full new list of {field}; the API replaces the whole list",
        fix=(
            f"send every {field} ingredient the recipe should keep. To remove all of "
            "them, do it in the Brewfather app"
        ),
    )
