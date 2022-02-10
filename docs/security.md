# Security

- The database, backups and exports are created with `0600` permissions;
  they contain customer pricing and balances.
- Every mutation requires a non-blank actor (`--actor` or
  `LINENLOOP_ACTOR`) and writes an audit row. This is **attribution, not
  authentication**: Linenloop trusts the operating-system account running
  it, the same trust boundary as the database file itself. Anyone who can
  run the CLI against the database can act as any actor name. Protect the
  file and the machine accordingly.
- No secrets are stored in the database or the repository. Configuration
  comes from command-line flags and the environment variables documented
  in `.env.example` (database path, actor name, log level and format).
  Structured logs carry command names, the actor, exit status and
  durations — never customer data or prices.
- The container image runs as a non-root user with the database on a
  dedicated volume. Releases publish through PyPI trusted publishing
  (OIDC), so no long-lived publishing token exists.
- All SQL values are bound parameters. The few places that interpolate a
  table or column name draw from closed allowlists in code, never from
  user input.
- Import refuses unknown tables and fields and reports partial success as
  partial (exit 1), so a malformed file cannot silently drop data.
- Dependencies: the runtime is standard-library only. Development
  dependencies are locked in `uv.lock`, audited in CI with pip-audit, and
  kept current by Dependabot.
