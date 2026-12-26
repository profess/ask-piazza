# Public release

## Problem

The server can only be run from a checkout, and its docs cover only Codex. The
README links to a `CONTRIBUTING.md` that does not exist, and there is no changelog,
security policy or Windows test.

## Technical Plan

Release 0.2.0 to PyPI from a git tag, attach a Claude Desktop bundle to the GitHub
release, and list the server in the official MCP registry. Use short-lived identity
tokens (OIDC), so no publishing secret is stored.

### Baseline

- Repository `profess/ask-piazza`, default branch `main`. Package `ask-piazza`,
  module `ask_piazza`, version 0.1.0 in `pyproject.toml` and repeated in
  `src/ask_piazza/server.py`. Build backend `uv_build`. Tag `v0.1.0` exists; nothing
  is on PyPI.
- `.github/workflows/ci.yml` has jobs `test` (Ubuntu, Python 3.10-3.14, and macOS
  3.14), `quality` and `package` (builds, installs the wheel in a clean environment
  and runs `scripts/smoke_stdio.py`). Actions are pinned by commit SHA.
- `scripts/smoke_stdio.py COMMAND...` checks a stdio handshake and the tool list.
- `ask-piazza login`, `login --cookie` and `logout` exist.

## Alternatives

- **Publish by hand with an API token:** rejected. It is easy to leak and to forget.
- **Docker image or hosted server:** rejected. A hosted server would hold students'
  sessions, and Docker makes login harder.
- **Bundle all Python dependencies in the desktop bundle:** rejected. Some are
  compiled per platform. The bundle runs `uvx` instead, so it needs `uv` installed.

## Detailed Implementation

### One version number

`pyproject.toml` owns the version. `server.py` uses
`importlib.metadata.version("ask-piazza")`. Set 0.2.0 and refresh `uv.lock`. Add
`tests/test_release_metadata.py`, which checks that `server.json` (both version
fields), `manifest.json` (its version and the pinned `ask-piazza==` argument) and the
newest `CHANGELOG.md` heading match `pyproject.toml`. Python 3.10 has no `tomllib`,
so read the version with a regular expression anchored to the `[project]` table.

### Package metadata

In `pyproject.toml` add `keywords`, `classifiers` (Python 3.10-3.14, "Intended
Audience :: Education") and `[project.urls]` for Homepage, Issues and Changelog.
Remove the author's email address, since PyPI shows it publicly; keep the name.

### MCP registry

Put `<!-- mcp-name: io.github.profess/ask-piazza -->` on its own line under the
README title. The registry reads it from the PyPI page to prove ownership. Add
`server.json`:

```json
{
  "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
  "name": "io.github.profess/ask-piazza",
  "title": "Ask Piazza",
  "description": "Ask your AI assistant about your Piazza courses. Read-only and unofficial.",
  "repository": {"url": "https://github.com/profess/ask-piazza", "source": "github"},
  "version": "0.2.0",
  "packages": [
    {
      "registryType": "pypi",
      "identifier": "ask-piazza",
      "version": "0.2.0",
      "transport": {"type": "stdio"}
    }
  ]
}
```

The description limit is 100 characters.

### Claude Desktop bundle

Add `manifest.json`, packed with `@anthropic-ai/mcpb` 2.1.2:

```json
{
  "manifest_version": "0.3",
  "name": "ask-piazza",
  "display_name": "Ask Piazza",
  "version": "0.2.0",
  "description": "Ask Claude about your Piazza courses. Read-only and unofficial.",
  "author": {"name": "mkslge"},
  "repository": {"type": "git", "url": "https://github.com/profess/ask-piazza"},
  "license": "MIT",
  "server": {
    "type": "python",
    "entry_point": "src/ask_piazza/__init__.py",
    "mcp_config": {"command": "uvx", "args": ["ask-piazza==0.2.0"]}
  },
  "compatibility": {"platforms": ["darwin", "win32", "linux"]}
}
```

It has no credential fields: users run `uvx ask-piazza login` once. Pack from a
temporary folder holding only `manifest.json`, `README.md`, `LICENSE` and
`src/ask_piazza/`, so `.env` and other local files can never be included.

### Continuous integration

- Add `windows-latest` with Python 3.14 to the `test` matrix. Fix portability
  problems in code rather than skipping tests; only POSIX file-mode checks may be
  skipped. Pass `encoding="utf-8"` wherever text files are read or written.
- In `quality`, run `npx --yes @anthropic-ai/mcpb@2.1.2 validate manifest.json`.

### `.github/workflows/publish.yml`

Runs only on pushed tags matching `v*`. Top-level permission: `contents: read`.
Pin every action by commit SHA, reusing those in `ci.yml`.

| Job | Needs | Does |
| --- | --- | --- |
| `build` | - | Fail unless the tag equals `v` plus the project version. Run all checks from `AGENTS.md`. Build, smoke-test the installed wheel as `ci.yml` does, pack the bundle as `ask-piazza.mcpb`, upload `dist/` and the bundle as separate artifacts. |
| `pypi` | `build` | Environment `pypi`, permission `id-token: write`. Download `dist/` and publish with `pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086` (v1.14.3). |
| `github-release` | `pypi` | Permission `contents: write`. Create the release with the matching changelog section, the wheel, the source archive and the bundle, using `gh release create`. |
| `registry` | `pypi` | Permission `id-token: write`. Wait until PyPI serves the version (every 10 seconds, up to 5 minutes). Install `mcp-publisher` v1.8.43, then `mcp-publisher login github-oidc` and `mcp-publisher publish`. |

Verify `mcp-publisher` before unpacking it, following the official guide at
<https://modelcontextprotocol.io/registry/github-actions>: `cosign verify-blob` with
the archive's `.sigstore.json` bundle, certificate identity
`https://github.com/modelcontextprotocol/registry/.github/workflows/release.yml@refs/tags/v1.8.43`
and issuer `https://token.actions.githubusercontent.com`. Install cosign with
`sigstore/cosign-installer@6f9f17788090df1f26f669e9d70d6ae9567deba6` (v4.1.2).
The last two jobs also check out the repository, for `CHANGELOG.md` and `server.json`.
Use `actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333` (v8.0.2).

### Documents

| File | Content |
| --- | --- |
| `README.md` | Tagline, three-step quick start, example questions, tool and prompt tables, privacy, limitations, troubleshooting. Move the rest to `docs/`. |
| `docs/clients.md` | Setup for Claude Code, Claude Desktop, Codex, Cursor and VS Code, all running `uvx ask-piazza`. Check each against that client's current documentation. Note that desktop apps may not find `uvx` on `PATH`, and that its full path then works. |
| `CONTRIBUTING.md` | Repository layout, setup, checks, test rules (link to `AGENTS.md`), no live calls in tests |
| `SECURITY.md` | Supported version: latest. Report through GitHub private vulnerability reporting. What the session file grants and how to revoke it. |
| `CHANGELOG.md` | Keep a Changelog format, with 0.2.0 and 0.1.0 |
| `.github/ISSUE_TEMPLATE/bug_report.yml` | Version, client, system, error text, and a warning not to paste cookies, course IDs or post content |

The README must say plainly that this is not affiliated with Piazza, uses
unpublished endpoints that can break, and that Piazza's terms restrict automated
access, so users should check that it is acceptable for them. It must also say that
post text returned by the tools goes to the user's AI provider.

### Owner steps

These need the repository owner. An implementer must not do them, and must not push
a tag:

1. On PyPI, add a pending trusted publisher: project `ask-piazza`, owner `profess`,
   repository `ask-piazza`, workflow `publish.yml`, environment `pypi`.
2. On GitHub, create the environment `pypi` with the owner as required reviewer, and
   turn on private vulnerability reporting.
3. Set the repository description to the tagline, with topics `mcp`, `mcp-server`,
   `piazza`, `education`.
4. Merge, then push the tag `v0.2.0`.

PyPI does not reserve the name until the first upload.

### Done when

CI passes on Linux, macOS and Windows; the bundle and `server.json` validate; every
README link to a local file resolves; and the owner steps are listed in the pull
request. After the owner publishes, `uvx ask-piazza --version` in an empty folder
prints 0.2.0.
