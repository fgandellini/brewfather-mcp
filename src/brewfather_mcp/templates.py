"""Recipe templates: recipes tagged `template` in the app that new recipes start from.

create_recipe copies a template (equipment, water, mash, fermentation, formulas, unit
defaults, folder, ...) and applies the caller's fields on top. The API has no copy
endpoint (checked 2026-12-08), so a copy is a read of the template plus a create; a
live test kept every template field except the ones below that Brewfather manages.
"""

import os
from dataclasses import dataclass

from .api import BrewfatherClient, ListQueryParams
from .errors import BrewfatherError, ErrorCode, Problem
from .validation import CALCULATED_RECIPE_FIELDS

TEMPLATE_TAG = "template"
DEFAULT_TEMPLATE_SETTING = "BREWFATHER_MCP_DEFAULT_TEMPLATE_RECIPE"
DEFAULT_TEMPLATE_NAME = "Beer Template"
# The value of create_recipe's template parameter that means "the default template"
USE_DEFAULT = "default"

# Fields of a recipe that Brewfather sets for each recipe; a copy must not carry them.
# Fields that start with "_" (ID, revision, timestamps, owner) are left out as well.
NOT_COPIED = CALCULATED_RECIPE_FIELDS | {"name", "createdAt", "updatedAt", "public", "nutrition"}

# Values shown in the create result, to tell the caller what came from the template
SETTINGS_SHOWN = ("equipment", "water", "mash", "fermentation", "style")


def default_template_name() -> str:
    return os.environ.get(DEFAULT_TEMPLATE_SETTING) or DEFAULT_TEMPLATE_NAME


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    equipment: str | None


async def list_templates(client: BrewfatherClient) -> list[Template]:
    """Every recipe tagged `template` (case-insensitive). One list call."""
    recipes = await client.get_recipes_list(ListQueryParams(include=["searchTags"]))
    return [
        Template(r.id, r.name, r.equipment.name if r.equipment else None)
        for r in recipes.root
        if any(tag.strip().lower() == TEMPLATE_TAG for tag in r.search_tags or [])
    ]


def _available(templates: list[Template]) -> str:
    if not templates:
        return f"no recipe has the tag '{TEMPLATE_TAG}'"
    return "the templates are " + ", ".join(repr(t.name) for t in templates)


async def find_template(client: BrewfatherClient, name: str) -> Template:
    """The template with this name (case-insensitive). Refuses none or several."""
    templates = await list_templates(client)
    matches = [t for t in templates if t.name.strip().lower() == name.strip().lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise BrewfatherError(
            Problem(
                ErrorCode.NOT_FOUND,
                field="template",
                got=name,
                expected=f"the name of a recipe tagged '{TEMPLATE_TAG}'; {_available(templates)}",
                fix="use one of the names from list_recipe_templates, or template=null to "
                "create the recipe without a template (only when the user asks for that)",
            )
        )
    raise BrewfatherError(
        Problem(
            ErrorCode.CONFLICT,
            field="template",
            got=name,
            expected="one template with this name; IDs " + ", ".join(t.id for t in matches),
            fix="ask the user to rename or untag one of them in the Brewfather app",
        )
    )


async def template_fields(client: BrewfatherClient, template: Template) -> dict[str, object]:
    """The template's recipe fields to copy: everything but what Brewfather sets itself.

    The template's own tag is removed, so a copy is not a template."""
    # Raw data: a copy must not depend on the models accepting every template
    data = await client.get_recipe_data(template.id)
    fields = {
        key: value
        for key, value in data.items()
        if not key.startswith("_") and key not in NOT_COPIED
    }
    tags = fields.get("searchTags")
    if isinstance(tags, list):
        fields["searchTags"] = [
            tag for tag in tags if not (isinstance(tag, str) and tag.strip().lower() == TEMPLATE_TAG)
        ]
    return fields


def _setting_name(value: object) -> str | None:
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str) and name:
            return name
        source = value.get("source")  # water profiles name their source
        if isinstance(source, dict) and source.get("name"):
            return str(source["name"])
    return None


def describe_copy(
    template: Template, copied: dict[str, object], caller: dict[str, object]
) -> str:
    """The lines of the create result that say what came from the template."""
    from_template = [
        f"{key} {name!r}"
        for key in SETTINGS_SHOWN
        if key not in caller and (name := _setting_name(copied.get(key)))
    ]
    lines = [f"From template {template.name!r} (ID {template.id}): "
             + (", ".join(from_template) + ", and all other settings." if from_template
                else "all settings.")]
    replaced = sorted(key for key in caller if key in copied and copied[key] != caller[key])
    if replaced:
        lines.append("Your fields replaced the template values of: " + ", ".join(replaced) + ".")
    return "\n".join(lines)


def equipment_notes(body: dict[str, object]) -> list[str]:
    """Recipe values that differ from the values of its equipment profile.

    Not refused: the caller's values win. The note lets the caller tell the user."""
    equipment = body.get("equipment")
    if not isinstance(equipment, dict):
        return []
    notes = []
    for key, unit in (("batchSize", "L"), ("boilTime", "min"), ("efficiency", "%")):
        recipe_value, profile_value = body.get(key), equipment.get(key)
        if (
            isinstance(recipe_value, (int, float))
            and isinstance(profile_value, (int, float))
            and recipe_value != profile_value
        ):
            notes.append(
                f"Note: {key} {recipe_value} {unit} differs from the equipment "
                f"{key} {profile_value} {unit} ({equipment.get('name')!r})."
            )
    return notes
