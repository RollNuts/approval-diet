# Contributing

Thanks for looking. This project stays small on purpose: Python standard
library only, offline by default, no telemetry, no vendor lock-in.

## Run the tests

```console
python -m unittest discover -s tests -v
```

Python 3.11+ is required. There is nothing to install.

## Good first contributions

- A new example action under `examples/actions/` with the expected level
  explained in the pull request.
- A policy example for a real workflow (posting pipeline, release notes,
  file cleanup) that contains no personal data.
- Documentation fixes, especially where the security boundary is unclear.
- A platform adapter sketch in `docs/` that consumes an authorized
  proposal without holding credentials in this codebase.

## Rules that keep the diet working

1. **Fail closed.** Unknown or malformed input must never become `auto`.
2. **No new runtime dependencies.** Standard library only.
3. **No network, no telemetry** in the core package.
4. **No secrets in fixtures.** Use synthetic examples only; never paste
   real tokens, paths, addresses, or account names into issues or tests.
5. **One authorization, one use.** Changes to approval, consumption, or
   fingerprint logic need a test that proves replay still fails.

## Pull requests

- Keep the change to one concern.
- Add or update tests for behavior changes.
- State the risk level your change touches (`auto` / `batch` / `ask` /
  `deny`) and why it cannot silently lower a floor.
