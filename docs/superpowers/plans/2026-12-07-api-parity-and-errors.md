# API parity, cross-consistency checks and error handling: plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Every tool error tells the caller (an LLM) what went wrong, where, and how to fix it, through one shared mechanism. Recipe writes are refused when an ingredient is not in the inventory. The parity gaps in `docs/api-coverage.md` are closed.

**Audit:** `docs/api-coverage.md` (2026-12-07).

**Branch:** `feat/api-parity-and-errors`. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Facts found in the audit

- Recipe ingredients link to inventory items through `_id`. Checked live on recipes "ImPorter" and "Canary": every ingredient `_id` was equal to the `_id` of an inventory item of the same kind, except the hop "Citra" in "Canary" (`_id` `new-v3Mm...`), which is not in the inventory. So **real recipes already contain ingredients that are not in the inventory** (see decision D1).
- The unfiltered inventory list contains items with no stock. The check must use it, not `inventory_exists=true`.
- `mcp` 1.30.0 (in `uv.lock`) and 1.12.4 (bundled by `pywrangler`) handle tool exceptions in the same way: any exception becomes `isError: true` with the text `Error executing tool <name>: <message>`. So raising `ToolError` works in both. The formatted block starts on a new line after that prefix.
- The API returns useful 400 bodies (a JSON array of validation errors). Today the caller does not see them.
- Some results are errors but are returned as normal text: `Invalid request: ...` and `No update parameters provided.`. They become tool errors.

## Error design

`src/brewfather_mcp/errors.py`:

- `ErrorCode(StrEnum)`: `INVALID_FIELD` (wrong type or enum value), `UNKNOWN_FIELD`, `MISSING_FIELD`, `OUT_OF_RANGE`, `CONFLICT` (incompatible parameters, for example a field both set and cleared), `INVENTORY_ITEM_NOT_FOUND`, `NOT_FOUND`, `API_REJECTED` (API 400/422, with its body), `AUTH_FAILED` (401), `PERMISSION_DENIED` (403: the key does not have the scope), `RATE_LIMITED`, `API_ERROR` (5xx and unexpected exceptions).
- `Problem` (dataclass): `code`, `field` (path such as `hops[2]._id`), `got`, `expected`, `fix`.
- `BrewfatherError(Exception)`: holds one or more `Problem`s, so one response can name every problem.
- `format_error(error) -> str`: one text block per problem, in the format of the task (`ERROR <CODE>`, `field:`, `got:`, `expected:`, `fix:`). With more than one problem, a first line says how many.
- `tool_errors(name)`: decorator that runs the tool and turns `BrewfatherError` into `ToolError(format_error(...))`. Any other exception is logged with traceback and becomes `API_ERROR` with a readable message.
- `server.py` gets one `brewfather_tool(name, description)` helper that applies `mcp.tool` and `tool_errors` together. Tools use only this helper; `@mcp.tool` is not used directly.
- `api.py`: `_check_response` maps status codes to `BrewfatherError`. Request methods get the resource kind and ID, so a 404 says for example "recipe ID `x` not found; use `find_recipes` or `list_recipes` to get a valid ID". `RateLimitError` becomes a `BrewfatherError` with `RATE_LIMITED` (the `Retry-After` text stays). The missing-credentials `ValueError` becomes `AUTH_FAILED`.
- `validation.py` raises `BrewfatherError` with field paths and collects **all** problems of one payload before it raises (today it stops at the first one). It stays free of HTTP and MCP imports.

## Tasks, in order of value

### Task 1: Error module (TDD)

- [x] Tests first in `tests/test_errors.py`: formatter output for one and for several problems; `got` with `None`, text and lists; decorator turns `BrewfatherError` into `ToolError`; decorator turns `RuntimeError` into `API_ERROR` and logs the traceback.
- [x] Implement `errors.py`. Full coverage.
- [x] Commit `feat: add shared error codes and formatter`.

### Task 2: Map every failure path

- [x] `api.py`: status mapping (400/422 with body, 401, 403, 404 with ID and list tool, 429, 5xx), respx tests for each.
- [x] `validation.py`: structured problems, collect all, field paths. Update `tests/test_validation.py` to assert codes and fields, not message text.
- [x] `server.py`: `brewfather_tool` helper on every tool; remove every `try/except: logger.exception; raise`; replace every `return "Invalid request: ..."` with a raised `BrewfatherError`. `inventory_summary` keeps working when one kind fails, but it names the failed kind instead of showing it as empty.
- [x] Update the server tests to the new error results.
- [x] Commit `feat: return structured tool errors from every tool`.

### Task 3: Make the convention hard to forget

- [x] `tests/test_contract.py`:
  - every registered tool name appears in `docs/api-coverage.md`;
  - every registered tool, called with a client mock whose every method raises, returns a tool error that starts with `ERROR <known code>` (arguments built from each tool's input schema);
  - every `ErrorCode` is in the "Error handling" section of `CLAUDE.md`, and a table test maps each code to one scenario that produces it (the test fails when a code has no scenario).
- [x] `CLAUDE.md`: "Error handling" section (format, codes, the wrapper rule, how to add a code) and "New tool checklist" (wrapper, error-path tests, coverage row, README).
- [x] Check by hand once: remove the wrapper from one tool and one row from the coverage file; the contract tests must fail. Restore.
- [x] Commit `test: add contract tests for tool errors and coverage`.

### Task 4: Inventory link check (`consistency.py`)

- [x] `check_recipe_ingredients(client, fields) -> None`: for each ingredient list in `fields` (only the lists that are sent), read the inventory of that kind once (unfiltered) and refuse every ingredient whose `_id` is missing or unknown. One `INVENTORY_ITEM_NOT_FOUND` problem per bad ingredient, with field `hops[2]`, its name, and a fix that names `create_inventory_item(kind="hops", ...)` and `list_inventory(kind="hops", name="...")`. At most 4 list calls per write.
- [x] Call it from `create_recipe` and `update_recipe`, after field validation and before the write.
- [x] Tests with a mocked client: all valid; one missing `_id`; several bad ingredients in two lists (all named in one error); lists not sent are not read. Full coverage.
- [x] Commit `feat: refuse recipe ingredients that are not in the inventory`.

### Task 5: Parity gaps

1. [x] `list_inventory`: add `negative_only` (`inventory_negative=true`); refuse it together with `in_stock_only` (`CONFLICT`).
2. [x] `find_batches` and `find_recipes`: add `order_by` and `order_by_direction`.
3. [x] `RECIPE_FIELDS`: add `img_url` (text).
4. [x] `get_misc_detail`: show all documented Misc fields.
5. [x] `list_inventory_categories`: add `miscs` (bug).
6. [x] Per-kind list tools (`list_fermentables`, `list_hops`, `list_yeasts`, `list_misc_items`): see decision D3.
7. [x] Undocumented inventory fields: see decision D4.
- [x] Update `docs/api-coverage.md` and `README.md` with each change. One commit per item.

### Task 6: Validation and PR

- [x] `uv run pytest --cov`: `errors.py`, `consistency.py` and `validation.py` at 100%.
- [x] `uv run pywrangler deploy --dry-run` with Node 22.
- [x] `mcpt` over stdio: every read tool against the real account; bad calls (unknown field, value out of range, unknown recipe ID, recipe with an ingredient not in inventory). Copy the outputs.
- [x] Extend `scripts/live_check_writes.py`: refused recipe with a non-inventory ingredient (no write is sent), accepted recipe with an inventory ingredient (the scratch hop), plus new write paths. Run with `--yes` after approval. List the scratch items in the PR.
- [x] Open the PR with the coverage summary and 3-4 error examples.

## Further cross-checks (proposed, not in the tasks above)

Each one needs your approval. API calls are per write.

| # | Check | Tool | Code | Calls |
|---|---|---|---|---|
| C1 | Refuse a new inventory item whose name already exists in the same kind (case-insensitive). The fix gives the existing ID and says to use `update_inventory_item` or `set_inventory` | `create_inventory_item` | `DUPLICATE_ITEM` (new) | 1 list |
| C2 | Ingredient `_id` found, but its `name` differs from the inventory name: refuse (the recipe would show one name and use another item) | `create_recipe`, `update_recipe` | `INVENTORY_ITEM_MISMATCH` (new) | 0 extra |
| C3 | Validate the ingredient objects themselves: enums (`use`, `type`, `form`), `amount` > 0, hop `alpha` 0-100, `time` ≥ 0 | `create_recipe`, `update_recipe` | existing codes | 0 |
| C4 | Refuse an `adjust` that makes the stock negative, unless `allow_negative=true` | `set_inventory` | `OUT_OF_RANGE` | 1 detail |
| C5 | Refuse `measuredFg` higher than `measuredOg` (reads the other value from the batch when only one is sent) | `update_batch` | `OUT_OF_RANGE` | 0-1 detail |

## Decisions (review of 2026-12-07)

- **D1. Inventory link rule: strict.** Approved as specified. "Canary" has a hop "Citra" that is not in the inventory; the user will update the inventory.
- **D2. Batch creation probe: done.** `POST /v2/batches` returned `404 Cannot POST /v2/batches`. Recorded in `docs/api-coverage.md`.
- **D3. Per-kind list tools: merged (approved).** The user asked what the difference is. Both kinds of tool call the same API endpoint (the API has no generic inventory endpoint). `list_hops` and the other per-kind tools show only items in stock, with 5-6 lines per item that include kind-specific fields (alpha, type, use, supplier, attenuation). `list_inventory` shows one line per item (`ID | name | stock`) and has filters and ordering. Done: `list_inventory` shows the kind-specific fields, `in_stock_only` defaults to true, and the four per-kind tools are removed.
- **D4. Undocumented inventory fields: tested.** Stored, but the API stores any field (see `docs/api-coverage.md`). Add them to the allowlist for every kind whose Brewfather items return them. Dates are epoch milliseconds.
- **D5. Cross-checks: C1-C5 approved.** Implement them in Task 4 after the inventory link check.

## Outcome (2026-12-07)

All tasks are done. Differences from the plan:

- `mcpt` is not installed on the development machine. The stdio check used the MCP Python SDK stdio client with the same server command; it sees the same `isError` and text.
- The stdio check found two model bugs (an inventory item without `type`, a batch recipe without water pH values). Both broke whole tool calls; the fields are optional now.
- Check C3 was run on the ingredients of all 24 real recipes before it was enabled. Brewfather stores `""` for an unset `use`, so empty strings in ingredients are accepted.
- C5 (FG above OG) has no live check: batches cannot be created, so there is no scratch batch.
