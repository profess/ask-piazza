# Contributing

Bug reports and small, focused pull requests are welcome. For a larger change, open an
issue first.

## Set up

You need Python 3.10 through 3.14 and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/profess/ask-piazza
cd ask-piazza
uv sync --locked
uv run ask-piazza login
```

To use your checkout from an MCP client, give the client this command, with the
absolute path of your checkout:

```bash
uv --directory /absolute/path/to/ask-piazza run --frozen ask-piazza
```

`./scripts/update_mcp_server.sh` registers it with Codex, replacing an existing
`ask-piazza` entry. A checkout also reads settings from a `.env` file, as described in
[the reference](docs/reference.md#advanced-configuration).

## Repository layout

| Path | Contents |
| --- | --- |
| `src/ask_piazza/server.py` | Creates the MCP server |
| `src/ask_piazza/cli.py` | `login`, `logout` and `--version` |
| `src/ask_piazza/mcp_tools/` | Tool descriptions, inputs and thin handlers |
| `src/ask_piazza/mcp_prompts/` | Prompt text and server instructions |
| `src/ask_piazza/mcp_schemas/` | Output schemas |
| `src/ask_piazza/services/piazza/` | Piazza client, session file, cleanup of post text, and tool logic |
| `src/ask_piazza/config/` | Settings |
| `tests/` | Tests, with a fake Piazza client |
| `docs/plans/` | Design documents for each feature |

[AGENTS.md](AGENTS.md) has the architecture rules and test rules. They apply to people
as well as coding agents.

## Checks

```bash
uv lock --check
uv run --frozen pytest -q
uv run --frozen python scripts/check_test_quality.py tests
uv run --frozen python -m compileall -q src/ask_piazza tests scripts
uv build
```

To debug the server with MCP Inspector:

```bash
npx @modelcontextprotocol/inspector \
  uv --directory /absolute/path/to/ask-piazza run --frozen ask-piazza
```

To build the Claude Desktop bundle from your last commit and check that it starts:

```bash
scripts/pack_bundle.sh ask-piazza.mcpb
python3 scripts/check_bundle.py ask-piazza.mcpb
```

## Tests and private data

- Tests never contact Piazza. Use the fakes in `tests/`.
- Every test must protect a specific behavior.
- Never put real cookies, passwords, course IDs, names or post content in code, tests,
  issues or pull requests.
- `scripts/inspect_piazza_shapes.py` does contact Piazza with your account. It prints
  only field names, types and counts. Run it only when you mean to.
