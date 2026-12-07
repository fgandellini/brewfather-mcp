"""Exercise the write tools against the real Brewfather account.

Creates ONE scratch recipe and ONE scratch hop (names start with ZZ-MCP-SCRATCH) and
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
    match = re.search(r"with ID (\S+)\.$", result)
    if not match:
        raise SystemExit(f"no ID in the tool result: {result!r}")
    return match.group(1)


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
    recipe_id = new_id(
        await server.create_recipe(name=name, fields={"type": "All Grain", "batchSize": 20.0})
    )
    print(f"  created recipe {recipe_id}")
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
