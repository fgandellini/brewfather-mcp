"""Exercise the write tools against the real Brewfather account.

Creates ONE scratch recipe (from the default template) and ONE scratch hop (names start with ZZ-MCP-SCRATCH) and
touches nothing else. The server has no delete tools, so remove both items in the
Brewfather app afterwards.

The checks call the MCP tool functions, so they cover the whole path: validation,
the cross-consistency checks, the error format and the API. Calls that must be
refused are refused before anything is written.

Usage: PYTHONPATH=src uv run python scripts/live_check_writes.py --yes
Needs BREWFATHER_API_USER_ID and BREWFATHER_API_KEY (from .env) with the recipes.write
and inventory.write scopes. About 30 API calls.
"""

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime

from dotenv import load_dotenv
from mcp.server.fastmcp.exceptions import ToolError

from brewfather_mcp import server
from brewfather_mcp.readings import parse_day

failures: list[str] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    print(f"  [{'ok' if ok else 'FAIL'}] {label}" + (f": {detail}" if detail else ""))
    if not ok:
        failures.append(label)


async def refused(label: str, call, code: str) -> None:
    """The tool call must fail with the given error code."""
    try:
        result = await call
    except ToolError as error:
        codes = re.findall(r"^ERROR ([A-Z_]+)$", str(error), re.M)
        check(label, code in codes, codes)
        return
    check(label, False, f"was not refused: {result}")


def new_id(result: str) -> str:
    match = re.search(r"with ID (\S+)\.$", result, re.M)
    if not match:
        raise SystemExit(f"no ID in the tool result: {result!r}")
    return match.group(1)


def _same_steps(a: object, b: object) -> bool:
    """Brewfather fills empty defaults in steps (name "", rampTime null) on create."""
    if not (isinstance(a, dict) and isinstance(b, dict)) or a.get("name") != b.get("name"):
        return False
    steps_a, steps_b = a.get("steps") or [], b.get("steps") or []
    return len(steps_a) == len(steps_b) and all(
        {k: v for k, v in x.items() if v not in ("", None)} == {k: v for k, v in y.items() if v not in ("", None)}
        for x, y in zip(steps_a, steps_b)
    )


async def raw(path: str) -> dict:
    client = server.brewfather_client
    return json.loads(await client._make_request(client._build_url(path)))


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--yes", action="store_true", help="confirm writing scratch items to the account"
    )
    if not parser.parse_args().yes:
        print("Refusing to write to the real account without --yes.", file=sys.stderr)
        return 2

    load_dotenv()
    name = f"ZZ-MCP-SCRATCH {datetime.now():%Y-%m-%d %H:%M:%S}"

    print("== Inventory (hop) ==")
    hop_id = new_id(
        await server.create_inventory_item(
            kind="hops",
            name=name,
            fields={
                "alpha": 5.0,
                "type": "Pellet",
                "userNotes": "scratch item",
                "bestBeforeDate": "2027-03-31",
            },
            amount=10,
        )
    )
    print(f"  created hop {hop_id} with stock 10")
    item = await raw(f"inventory/hops/{hop_id}")
    check("userNotes stored", item.get("userNotes") == "scratch item", item.get("userNotes"))
    check(
        "bestBeforeDate stored as local midnight",
        item.get("bestBeforeDate") == parse_day("2027-03-31"),
        item.get("bestBeforeDate"),
    )
    await refused(
        "duplicate name refused (C1)",
        server.create_inventory_item(kind="hops", name=name.lower()),
        "DUPLICATE_ITEM",
    )
    await server.set_inventory(kind="hops", item_id=hop_id, adjust=-4)
    stock = (await server.brewfather_client.get_hop_detail(hop_id)).inventory
    check("stock after adjust -4 is 6", stock == 6, stock)
    await refused(
        "adjust below zero refused (C4)",
        server.set_inventory(kind="hops", item_id=hop_id, adjust=-100),
        "OUT_OF_RANGE",
    )
    await server.update_inventory_item(
        kind="hops", item_id=hop_id, fields={"userNotes": "updated", "manufacturingDate": None}
    )
    check(
        "update_inventory_item stored userNotes",
        (await raw(f"inventory/hops/{hop_id}")).get("userNotes") == "updated",
    )

    print("== Recipe ==")
    created = await server.create_recipe(name=name, fields={"type": "All Grain", "batchSize": 20.0})
    recipe_id = new_id(created)
    print(f"  created recipe {recipe_id} from the default template")
    print("  " + created.replace("\n", "\n  "))
    template = await server.templates.find_template(
        server.brewfather_client, server.templates.default_template_name()
    )
    source = await raw(f"recipes/{template.id}")
    copy = await raw(f"recipes/{recipe_id}")
    for key in ("equipment", "water", "mash", "fermentation", "fgFormula", "defaults", "folderRefs"):
        check(f"template {key} copied", copy.get(key) == source.get(key) or key in ("mash", "fermentation")
              and _same_steps(copy.get(key), source.get(key)))
    check("copy is not tagged template", "template" not in [t.lower() for t in copy.get("searchTags") or []],
          copy.get("searchTags"))
    check("caller batchSize wins over the template", copy.get("batchSize") == 20.0, copy.get("batchSize"))
    await server.update_recipe(
        recipe_id=recipe_id,
        fields={"notes": "scratch recipe created by live_check_writes.py", "batchSize": 23.0},
    )
    detail = await raw(f"recipes/{recipe_id}")
    check("notes and batchSize updated", detail.get("batchSize") == 23.0, detail.get("notes"))

    hop = {"_id": hop_id, "name": name, "amount": 20, "use": "Boil", "time": 60, "alpha": 5.0}
    await refused(
        "ingredient not in inventory refused",
        server.update_recipe(
            recipe_id=recipe_id,
            fields={"hops": [hop, {"_id": "not-a-real-id", "name": "Nelson", "amount": 5}]},
        ),
        "INVENTORY_ITEM_NOT_FOUND",
    )
    await refused(
        "ingredient name that differs from inventory refused (C2)",
        server.update_recipe(recipe_id=recipe_id, fields={"hops": [{**hop, "name": "Citra"}]}),
        "INVENTORY_ITEM_MISMATCH",
    )
    await refused(
        "ingredient value refused (C3)",
        server.update_recipe(recipe_id=recipe_id, fields={"hops": [{**hop, "alpha": 150}]}),
        "OUT_OF_RANGE",
    )
    check(
        "refused updates wrote nothing",
        "hops" not in (await raw(f"recipes/{recipe_id}")) or not (await raw(f"recipes/{recipe_id}"))["hops"],
    )
    await server.update_recipe(recipe_id=recipe_id, fields={"hops": [hop]})
    hops = (await raw(f"recipes/{recipe_id}")).get("hops") or []
    check(
        "recipe hop linked to the inventory hop",
        [h.get("_id") for h in hops] == [hop_id],
        [h.get("_id") for h in hops],
    )
    for field in ("og", "ibu", "color"):
        print(f"  calculated {field}: {detail.get(field)!r}")

    print("\nDelete these two items in the Brewfather app:")
    print(f"  recipe {recipe_id}  /  hop {hop_id}  (both named {name!r})")
    if failures:
        print(f"\n{len(failures)} check(s) failed: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
