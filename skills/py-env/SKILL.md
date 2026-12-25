---
name: py-env
description: Set up or fix a Python project with uv, ruff and pytest. Use when creating a new Python project, adding dependencies, or when the user would otherwise reach for pip, venv, poetry or requirements.txt.
---

# py-env

Use `uv` for everything Python. Never run bare `pip install` into the system Python.

## New project

1. `uv init --package <name>` for a library or CLI, or `uv init <name>` for a script-style app.
2. Add tools as dev dependencies: `uv add --dev ruff pytest`.
3. Add to `pyproject.toml`:
   ```toml
   [tool.ruff]
   line-length = 120

   [tool.ruff.lint]
   select = ["E", "F", "I", "UP", "B"]

   [tool.pytest.ini_options]
   testpaths = ["tests"]
   ```
4. Create `tests/test_smoke.py` with one passing test, then run `uv run pytest -q`.

## Day to day

| Need | Command |
|---|---|
| Add a dependency | `uv add <pkg>` (`--dev` for tools) |
| Run anything | `uv run <cmd>`, for example `uv run pytest -q` or `uv run python -m pkg` |
| Lint and format | `uv run ruff check --fix . && uv run ruff format .` |
| One-off script with deps | `uv run --with <pkg> script.py` or inline `# /// script` metadata |
| Global CLI tool | `uv tool install <pkg>` |
| Pin Python | `uv python pin 3.12` |

## Existing project with requirements.txt

`uv init --bare`, then `uv add -r requirements.txt`, and check that `uv run pytest` passes before deleting the old file.

## Done when

- `uv.lock` is committed.
- `uv run ruff check .` and `uv run pytest -q` both pass.
