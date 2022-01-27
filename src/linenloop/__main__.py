"""Allow ``python -m linenloop`` as an alias for the console script."""

from linenloop.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
