# Brewfather API v2 coverage

This file maps every Brewfather API v2 endpoint to the MCP tools that use it.
Update the row of an endpoint when you add or change a tool (see "New tool checklist" in `CLAUDE.md`).

Sources: https://docs.brewfather.app/api.md, https://docs.brewfather.app/api/types.md and https://docs.brewfather.app/api/enums.md (read 2026-12-07), plus read-only live calls.

Gap labels:

- **missing**: the API supports it and no tool exposes it.
- **partial**: a tool exposes it, but not completely.
- **intentionally excluded**: not exposed on purpose (the reason is given).

## Shared list parameters

All list endpoints (`GET /batches`, `GET /recipes`, `GET /inventory/{kind}`) accept `include`, `complete`, `limit` (max 50), `start_after`, `order_by` and `order_by_direction`. Batches also accept `status`. Inventory lists also accept `inventory_exists` and `inventory_negative`.

The MCP handles some of them in the same way for every list tool:

- `limit` and `start_after`: the client reads all pages (50 items per page) up to 500 items, so the caller does not page. **Intentionally excluded** as tool parameters. Above 500 items the result is cut and the search tools say so (`_truncation_note`).
- `include`: fixed per tool (`RECIPE_LIST_INCLUDE`, `BATCH_LIST_INCLUDE`) to show OG, FG, IBU, ABV and color. **Intentionally excluded**: tools return formatted text, not raw fields.
- `complete`: not used. **Intentionally excluded**: no tool needs full objects in a list, and it makes responses much larger.

All detail endpoints accept `include`. With no `include` the API returns all fields, so the MCP does not send it. **Intentionally excluded.**

Every detail tool shows the whole API response: a readable summary, then every field under `ALL API FIELDS` (`format_api_data` in `formatter.py`). The inventory detail tools show only the full fields. Fields that the models do not declare are kept too (`ApiData.api_data`), so a new API field shows without a code change.

Equipment profiles have no API endpoint. Each recipe (and the recipe in each batch) holds a copy of its profile in `equipment`. `get_recipe_detail` and `get_batch_detail` show its main values in the summary and all of it in the full fields.

## Batches

| Endpoint | Method | MCP tool | Params supported by API | Params exposed by MCP | Gaps | MCP-only checks |
|---|---|---|---|---|---|---|
| `/batches` | GET | `list_batches` | shared list params, `status` | `status`, `order_by`, `order_by_direction` | none besides the shared exclusions | `status` checked against the 6 valid values; `order_by_direction` must be `asc`/`desc` and needs `order_by` |
| `/batches` | GET | `find_batches` | same as above | `name`, `status`, `order_by`, `order_by_direction` | none besides the shared exclusions | local case-insensitive name match; truncation note above 500 items |
| `/batches/:id` | GET | `get_batch_detail` | `include` | `batch_id` | none | compares measured values with recipe targets (deltas) |
| `/batches/:id` | PATCH | `update_batch` | `status` and the 12 measured fields in the docs; `null` clears | all 12 fields, `status`, `clear_fields` | none | field allowlist, ranges from the docs, no NaN/infinity/bool, a field cannot be both set and cleared, `status` cannot be cleared; measured FG not above measured OG (reads the batch when only one is sent) |
| `/batches/:id` | DELETE | none | | | **intentionally excluded**: project rule, no delete tools and no `*.delete` scopes | |
| `/batches` | POST | none | does not exist | | **intentionally excluded**: no such endpoint (see "Batch creation" below) | |
| `/batches/:id/readings` | GET | `get_batch_readings_summary`, `get_batch_readings_curve` | none | summary: `limit` (1-100); curve: `points` (1-100), `since`, `until` | **partial**: no tool returns the full raw list. Intentional: a fermentation can have thousands of readings | curve averages readings into time buckets; summary adds a trend |
| `/batches/:id/readings/last` | GET | `get_batch_last_reading` | none | `batch_id` | none | |
| `/batches/:id/brewtracker` | GET | `get_batch_brewtracker` | none | `batch_id` | none | formatted stage and step progress |

## Recipes

| Endpoint | Method | MCP tool | Params supported by API | Params exposed by MCP | Gaps | MCP-only checks |
|---|---|---|---|---|---|---|
| `/recipes` | GET | `list_recipes` | shared list params | `order_by`, `order_by_direction` | none besides the shared exclusions | `order_by_direction` checks |
| `/recipes` | GET | `find_recipes` | same as above | `name`, `order_by`, `order_by_direction` | none besides the shared exclusions | local case-insensitive name match; truncation note |
| `/recipes/:id` | GET | `get_recipe_detail` | `include` | `recipe_id` | none | |
| `/recipes` | GET | `list_recipe_templates` | shared list params | none (`include=searchTags`) | none | only recipes tagged `template` (case-insensitive); marks the default template |
| `/recipes` | POST | `create_recipe` | every field of the Recipe Object except server-managed and calculated ones | `name`, `fields` (allowlist `RECIPE_FIELDS`), `template` | none | copies a template recipe first (see "Recipe templates"); allowlist rejects unknown and calculated fields (`og`, `ibu`, `data`, ...); `name` required; `type`, `ibuFormula` enums; ranges for `batchSize`, `efficiency`, `mashEfficiency`, `carbonation`; ingredient values (name, amount > 0, enums, hop alpha 0-100, time ≥ 0); every ingredient must be an inventory item of the same kind, by `_id`, with the inventory name |
| `/recipes/:id` | PATCH | `update_recipe` | same fields; shallow merge; `null` or `""` clears an optional field | `recipe_id`, `fields` | none | as create (only for the ingredient lists that are sent), plus: empty or `null` ingredient lists refused (they erase all ingredients); `null` only for `author`, `style`, `styleConformity` (the API allows `null` on more fields; `""` still clears text) |
| `/recipes/:id` | DELETE | none | | | **intentionally excluded**: project rule | |

### Recipe templates

The API has no copy endpoint (checked 2026-12-08: only `POST /recipes`). `create_recipe` copies a template itself (`templates.py`):

1. Find the template: a recipe tagged `template` in the app, by exact name (case-insensitive). One list call with `include=searchTags`. No match gives `NOT_FOUND` with the template names; two matches give `CONFLICT`.
2. Read it raw (`get_recipe_data`), and leave out the fields that Brewfather sets: every `_` field, `name`, `createdAt`, `updatedAt`, `public`, `nutrition` and the calculated fields (`CALCULATED_RECIPE_FIELDS`). Remove the `template` tag, so a copy is not a template.
3. Put the caller's validated fields on top (shallow: a list or object replaces the template's), check every ingredient against the inventory (also the template's), and create.

A live copy of the template (2026-12-08) kept equipment, water, mash, fermentation and every other setting. Brewfather filled empty defaults, added its own fields (`_uid`, `createdAt`, ...) and dropped the calculated ones. Templates' own settings (`fgFormula`, `defaults`, `folderRefs`, ...) are copied even if they are not in `RECIPE_FIELDS`, because they come from Brewfather. The caller can only send allowlisted fields.

`template` is `"default"` when the caller leaves it out (setting `BREWFATHER_MCP_DEFAULT_TEMPLATE_RECIPE`, `Beer Template` if unset), a template name, or `null` for no template.

The app's recipe tags are `searchTags`. The Recipe Object field `tags` is not shown in the app.

## Inventory

The four kinds (`fermentables`, `hops`, `miscs`, `yeasts`) have the same endpoints and the same list parameters.

| Endpoint | Method | MCP tool | Params supported by API | Params exposed by MCP | Gaps | MCP-only checks |
|---|---|---|---|---|---|---|
| `/inventory/fermentables` | GET | `list_inventory` | shared list params, `inventory_exists`, `inventory_negative` | `kind`, `name`, `in_stock_only` (= `inventory_exists`, default true), `negative_only` (= `inventory_negative`), `order_by`, `order_by_direction` | none besides the shared exclusions | `kind` checked; local name match; with a stock filter, `order_by` is applied locally (the API then orders only by stock, ascending, and refuses other fields with 400 "Error getting data", checked 2026-12-09); kind-specific columns (type, supplier); truncation note |
| `/inventory/hops` | GET | `list_inventory` | as fermentables | as fermentables | as fermentables | as fermentables; columns type, alpha, use |
| `/inventory/miscs` | GET | `list_inventory` | as fermentables | as fermentables | as fermentables | as fermentables; columns type, use |
| `/inventory/yeasts` | GET | `list_inventory` | as fermentables | as fermentables | as fermentables | as fermentables; columns type, form, attenuation |
| `/inventory/fermentables/:id` | GET | `get_fermentable_detail` | `include` | `identifier` | none | |
| `/inventory/hops/:id` | GET | `get_hop_detail` | `include` | `identifier` | none | |
| `/inventory/miscs/:id` | GET | `get_misc_detail` | `include` | `item_id` | none | |
| `/inventory/yeasts/:id` | GET | `get_yeast_detail` | `include` | `identifier` | none | |
| `/inventory/fermentables` | POST | `create_inventory_item` | Fermentable Object fields (server-managed ones ignored), `inventory` | `kind`, `name`, `fields`, `amount` (= `inventory`) | none | allowlist `INVENTORY_FIELDS` (with the undocumented fields below); enums from enums.md; numbers must be finite; days as `YYYY-MM-DD`; starting stock ≥ 0; no other item of the same kind with the same name |
| `/inventory/hops` | POST | `create_inventory_item` | Hop Object fields, `inventory` | as above | as above | as above |
| `/inventory/miscs` | POST | `create_inventory_item` | Misc Object fields, `inventory` | as above | as above | as above; `use` is required, because a batch copies the misc from the inventory item and not from the recipe |
| `/inventory/yeasts` | POST | `create_inventory_item` | Yeast Object fields, `inventory` | as above | as above | as above |
| `/inventory/fermentables/:id` | PATCH | `set_inventory` (stock), `update_inventory_item` (fields) | stock mode (`inventory`, `inventory_adjust`) or partial update; both can be combined in one call | `set_inventory`: `kind`, `item_id`, `amount` or `adjust`. `update_inventory_item`: `kind`, `item_id`, `fields` | **intentionally excluded**: stock and field changes in one call (two tools keep each call simple); numeric strings for stock (numbers only) | exactly one of `amount`/`adjust`; stock not below zero unless `allow_negative` (reads the item for a negative `adjust`); stock fields refused in `update_inventory_item`; `null` only for nullable fields; a new name must not belong to another item of the same kind |
| `/inventory/hops/:id` | PATCH | `set_inventory`, `update_inventory_item` | as fermentables | as fermentables | as fermentables | as fermentables |
| `/inventory/miscs/:id` | PATCH | `set_inventory`, `update_inventory_item` | as fermentables | as fermentables | as fermentables | as fermentables |
| `/inventory/yeasts/:id` | PATCH | `set_inventory`, `update_inventory_item` | as fermentables | as fermentables | as fermentables | as fermentables |
| `/inventory/{kind}/:id` | DELETE | none | | | **intentionally excluded**: project rule | |

### Undocumented inventory fields

The detail responses of items made by Brewfather contain fields that are not in the documented objects. For hops: `userNotes`, `bestBeforeDate`, `manufacturingDate`, `cohumulone`, `substitutes` and `usedIn`. The docs say that create and PATCH "validate and sanitize the same object shape returned by the corresponding GET endpoints".

Live check on a scratch hop (2026-12-07): a PATCH with these six fields returned `200 Updated`, and a GET returned every value unchanged (dates as epoch milliseconds). But a PATCH with the made-up field `zzProbeField` was also stored. So the API stores any field, and a stored value alone does not prove that the app uses it. The evidence that these fields are real is that Brewfather's own items return them. Status: **covered**. The allowlist has them for every kind whose Brewfather items return them: `userNotes`, `bestBeforeDate`, `manufacturingDate` (all kinds); `substitutes` (all but yeasts); `usedIn` (fermentables, hops); `cohumulone` (hops); `acid`, `cgdb`, `coarseFineDiff`, `fan`, `fgdb`, `friability`, `maxInBatch` (fermentables); `useFor` (miscs); `description`, `fermentsAll` (yeasts). Tools take days as `YYYY-MM-DD` and send local midnight in epoch milliseconds, which is how Brewfather stores a picked day.

Because the API stores unknown fields permanently, the MCP allowlists are the only protection against typos in field names.

## MCP-only tools and behaviors

| Tool / behavior | What it does | API calls |
|---|---|---|
| `inventory_summary` | Overview of all four inventory kinds; a kind that fails shows its error, and the tool fails only when all four fail | 4 list calls |
| `list_inventory_categories` | Static list of the four kinds, with the `kind` value and stock unit | none |
| `suggest_beer_styles` (prompt) | Prompt that asks for BJCP styles that fit the inventory | none |
| `find_batches`, `find_recipes`, `list_inventory` name filter | Local case-insensitive substring search (the API has no name filter) | 1 paginated list |
| `list_inventory` ordering with a stock filter | Local order by the API field name (text ignores case, missing values last); `order_by` is not sent to the API | none (same list call) |
| `get_batch_readings_curve` | Averages readings into N time buckets, optional day range | 1 |
| Write validation (`validation.py`) | Allowlists, enums and ranges before every write; every problem of a request is reported at once | none |
| Cross-consistency checks (`consistency.py`) | Recipe ingredients are inventory items (by `_id`, with the inventory name), no duplicate item names, no negative stock, FG not above OG | at most 1 list per inventory kind, or 1 detail read |
| Error format (`errors.py`) | Every error is an MCP tool error with a code, the field, what was sent, what was expected and how to fix it | none |
| Time display | All times in `BREWFATHER_MCP_TIMEZONE` with the zone name | none |

## Batch creation

Checked 2026-12-07. Result: the API cannot create a batch.

- The API docs list no `POST /v2/batches` and no endpoint that brews a recipe into a batch. The docs search (`api.md?ask=...`) answers: "The documented API v2 does not provide an endpoint to create a batch or brew a recipe into one."
- The changelog entry that opened API v2 writes lists recipe and inventory create, update and delete, batch measured-value updates and batch delete. It does not list batch create.
- No community client creates batches: the `mcp-server-brewfather` package on PyPI, `node-red-contrib-brewfather` and the Home Assistant integration only read or update batches.
- Live test: `POST /v2/batches` with body `{"name": ..., "recipe": <full scratch recipe object>}` returned `404` with the HTML body `Cannot POST /v2/batches`. This is the default answer of the web framework for a route that does not exist, not a validation error. The route does not exist.

## Error responses of the API

The API is not completely permissive. It returns:

- `400` with text (`Missing body`, `Missing ID`, `Invalid inventory`, `Invalid inventory_adjust`) or a JSON array of validation errors.
- `401` (bad credentials), `403` (the key does not have the scope), `404` (no such ID, or no reading/brew tracker for the batch), `429` (rate limit, with `Retry-After`).
- `200` with `Nothing to update` when an inventory PATCH has no valid field.

The MCP maps each of them to an error code (see "Error handling" in `CLAUDE.md`). For 400/422 the API's body is shown to the caller in `got`.
