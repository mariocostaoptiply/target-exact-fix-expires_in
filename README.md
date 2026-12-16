# target-exact

`target-exact` is a Singer target for Exact.

Build with the [Meltano Target SDK](https://sdk.meltano.com).

## Installation

- [ ] `Developer TODO:` Update the below as needed to correctly describe the install procedure. For instance, if you do not have a PyPi repo, or if you want users to directly install from your git repo, you can modify this step as appropriate.

```bash
pipx install target-exact
```

## Configuration

### Accepted Config Options

- [ ] `Developer TODO:` Provide a list of config options accepted by the target.

A full list of supported settings and capabilities for this
target is available by running:

```bash
target-exact --about
```

### Configure using environment variables

This Singer target will automatically import any environment variables within the working directory's
`.env` if the `--config=ENV` is provided, such that config values will be considered if a matching
environment variable is set either in the terminal context or in the `.env` file.

### Source Authentication and Authorization

- [ ] `Developer TODO:` If your target requires special access on the source system, or any special authentication requirements, provide those here.

## Usage

You can easily run `target-exact` by itself or in a pipeline using [Meltano](https://meltano.com/).

### Executing the Target Directly

```bash
target-exact --version
target-exact --help
# Test using the "Carbon Intensity" sample:
tap-carbon-intensity | target-exact --config /path/to/target-exact-config.json
```

## Developer Resources

- [ ] `Developer TODO:` As a first step, scan the entire project for the text "`TODO:`" and complete any recommended steps, deleting the "TODO" references once completed.

### Initialize your Development Environment

```bash
pipx install poetry
poetry install
```

### Create and Run Tests

Create tests within the `target_exact/tests` subfolder and
  then run:

```bash
poetry run pytest
```

You can also test the `target-exact` CLI interface directly using `poetry run`:

```bash
poetry run target-exact --help
```

### Testing with [Meltano](https://meltano.com/)

_**Note:** This target will work in any Singer environment and does not require Meltano.
Examples here are for convenience and to streamline end-to-end orchestration scenarios._

Your project comes with a custom `meltano.yml` project file already created. Open the `meltano.yml` and follow any _"TODO"_ items listed in
the file.

Next, install Meltano (if you haven't already) and any needed plugins:

```bash
# Install meltano
pipx install meltano
# Initialize meltano within this directory
cd target-exact
meltano install
```

Now you can test and orchestrate using Meltano:

```bash
# Test invocation:
meltano invoke target-exact --version
# OR run a test `elt` pipeline with the Carbon Intensity sample tap:
meltano elt tap-carbon-intensity target-exact
```

### SDK Dev Guide

See the [dev guide](https://sdk.meltano.com/en/latest/dev_guide.html) for more instructions on how to use the Meltano SDK to
develop your own Singer taps and targets.

### Purchase-order dates

`BuyOrders.transaction_date` accepts an ISO-8601 string or a datetime value.
The target parses string dates before formatting Exact's `OrderDate`.

### Purchase-order line delivery dates

`export_line_delivery_date` is a boolean, default `false`. When enabled, each
purchase-order line uses its supplied `receipt_date`, falling back to the header
receipt date when absent. When disabled or omitted, lines use the header receipt
date. The header date is unchanged.
To retain existing per-line date overrides, enable this flag.

Offline regression command:
`poetry run pytest -q target_exact/tests/test_line_delivery_date.py`.

### ShopOrder correlation metadata

The `ShopOrders` stream still creates one Exact ShopOrder per input record.
Callers can optionally supply `production_order_id` alongside the existing line `id`
to preserve the parent/line relationship in the target state:

```json
{
  "id": 900001,
  "externalId": 900001,
  "production_order_id": 800001,
  "product_remoteId": "11111111-1111-4111-8111-111111111111",
  "plannedQuantity": 12,
  "warehouse_remoteId": "22222222-2222-4222-8222-222222222222",
  "delivery_date": "2026-12-21T00:00:00Z"
}
```

After a successful Exact response, that record's bookmark contains:

```json
{
  "success": true,
  "id": "33333333-3333-4333-8333-333333333333",
  "externalId": 900001,
  "customData": {
    "production_order_id": "800001"
  }
}
```

The SDK also adds its existing `hash` field. `id` is the Exact ShopOrder GUID;
`externalId` remains the supplied line ID; it is not duplicated in `customData`.
The parent `production_order_id` is stored as a string. When supplied, it and the
line `id` must be non-empty strings or integers (not booleans); invalid metadata
fails before posting. Omitting `production_order_id` keeps legacy behaviour.

The export ETL already derives `production_order_id` from the BO line's
`buyOrderId`; retain it when generating Singer records rather than dropping it.
Realtime callers must supply that same parent field.

There is no realtime-specific flag and no additional Exact GET. Metadata is
kept record-local, excluded from the Exact request, and only returned on success.
The target requires Python 3.10, SDK 1.0.56 and Requests >=2.33,<3.
The Hotglue flow must also run Python 3.10. SDK 1.0.56 supports SCHEMA-level
`x-hotglue.target_state_fields` and `x-hotglue.target_state_include_hash`.
These enrich successful bookmarks from source fields; explicit target metadata
wins on overlapping keys. API requests depend on Hotglue forwarding these options
into the Singer SCHEMA message; live RT snapshot persistence still needs testing.

ShopOrder dates accept strings and SDK-parsed datetimes. String entry dates
are parsed into UTC; existing datetime entry-date formatting is retained.
Parsed planned dates are serialized with the existing target date helper
before the Exact request, rather than passing a datetime into JSON.

Correlation metadata does not change the SDK's replay hash. Already-successful
records remain duplicates, without another POST; old bookmarks are not backfilled.

This proves target state emission, not Hotglue RT snapshot persistence.
Before cutover, a dev RT write must confirm `CustomData` survives in the
`ShopOrders_<flow>.snapshot.csv` snapshot. The import ETL still needs to read it
to reconstruct the line-to-parent mapping; this target change does not implement
that parser or replace the existing export snapshot by itself.

Offline regression command:
`poetry run pytest -q target_exact/tests/test_shop_order_custom_data.py`.
