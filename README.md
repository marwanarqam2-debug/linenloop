# Linenloop

Linenloop is an operations CLI for industrial linen rental and commercial
laundry businesses: the companies that rent sheets, towels, table linen and
uniforms to hotels, hospitals and restaurants, collect the soiled stock, wash
it, and deliver clean stock back on a route.

It tracks customers and contracts with par levels, the item catalogue and
stock pools (plant, customer site, in transit, in wash, repair, retired),
planned deliveries and collections, wash batches, invoicing and payments in
USD cents, and a full audit trail of every mutation. Data lives in a single
SQLite database file you own.

## Quick start

```bash
pip install .
linenloop --db plant.db init
linenloop --db plant.db --actor sam customer add --code HTL-01 --name "Harbour Hotel" --kind hotel
linenloop --db plant.db --actor sam item add --code SHT-Q --name "Queen sheet" --category sheet --rental 1.85 --replacement 24.00 --weight-grams 650
linenloop --db plant.db customer list
linenloop --db plant.db --json report stock-summary
```

Every command accepts `--json` for machine-readable output. Exit codes are
consistent: `0` answered, `1` negative or partial answer, `2` unusable input
or environment. Mutations require an actor (`--actor` or `LINENLOOP_ACTOR`)
and are written to the audit trail.

## Documentation

- [Command reference](docs/commands.md)
- [Architecture](docs/architecture.md)
- [Operations runbook](docs/runbook.md)
- [Security](docs/security.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
mypy
```

## Licence

MIT. See [LICENSE](LICENSE).
