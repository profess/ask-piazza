# Set up your MCP client

First install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) and log in
to Piazza once in a terminal:

```bash
uvx ask-piazza login
```

If your school uses single sign-on, see
[logging in with a cookie](reference.md#log-in-with-a-browser-cookie).

Then follow the steps for your client, restart it, and ask: "List my Piazza courses."

## Claude Code

```bash
claude mcp add --scope user ask-piazza -- uvx ask-piazza
```

The prompts appear as `/ask-piazza:catch-up` and so on.
([Claude Code documentation](https://code.claude.com/docs/en/mcp))

## Claude Desktop

**With the bundle:** download `ask-piazza.mcpb` from the
[latest release](https://github.com/profess/ask-piazza/releases/latest). In Claude
Desktop, open **Settings > Extensions > Advanced settings**, click **Install
Extension...** and choose the file. Claude Desktop supplies Python for the bundle. You
still need `uv` for the login command above. To update, install the newer file.

**With the configuration file:** open **Settings > Developer > Edit Config** and add:

```json
{
  "mcpServers": {
    "ask-piazza": {
      "command": "uvx",
      "args": ["ask-piazza"]
    }
  }
}
```

([Claude Desktop documentation](https://modelcontextprotocol.io/docs/develop/connect-local-servers))

## Codex

```bash
codex mcp add ask-piazza -- uvx ask-piazza
```

The Codex command line, the IDE extension and the ChatGPT desktop app share this
setting. ([Codex documentation](https://developers.openai.com/codex/mcp))

## Cursor

Add this to `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "ask-piazza": {
      "command": "uvx",
      "args": ["ask-piazza"]
    }
  }
}
```

([Cursor documentation](https://cursor.com/docs/mcp))

## VS Code

Run **MCP: Add Server** from the Command Palette and choose **Copilot Global**, or add
this to `~/.copilot/mcp-config.json`:

```json
{
  "mcpServers": {
    "ask-piazza": {
      "type": "stdio",
      "command": "uvx",
      "args": ["ask-piazza"],
      "tools": ["*"]
    }
  }
}
```

([VS Code documentation](https://code.visualstudio.com/docs/agents/reference/mcp-configuration))

## If the client cannot find `uvx`

Desktop apps often do not see the same `PATH` as your terminal. Find the full path with
`which uvx` on macOS and Linux, or `where uvx` on Windows, and use it as the command. In
JSON on Windows, write each backslash twice.

## Update

`uvx` keeps using the version it downloaded first. To get the newest one, run this and
restart the client:

```bash
uvx ask-piazza@latest --version
```
