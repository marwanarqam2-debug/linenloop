# Contributing

Thanks for helping improve Linenloop.

## Setup

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
mypy
python3 scripts/check_duplication.py src tests
```

## Ground rules

- Rules live in domain modules; the CLI only parses, calls and formats.
- Invalid input fails loudly with a typed error. Never silently clamp,
  default, correct or skip.
- Money is integer USD cents. Prices parse exactly; fractional cents are
  refused.
- Every mutation takes an actor and writes an audit row, inside one
  transaction.
- Tests assert outcomes (exact values, error codes, exit codes), not
  structure. Seed through domain functions, not raw inserts, where the
  domain can express the state.
- Documentation must match the parser and the code; if you change a flag,
  change `docs/commands.md` in the same commit.
- Conventional-commit messages (`feat:`, `fix:`, `docs:`, `test:`,
  `refactor:`, `chore:`), one self-contained change per commit, tests
  green at every commit.
