# Imladris

Imladris lets your AI coding assistant convene a panel of independent language models on a hard question, compare their answers for agreements, disagreements, and blind spots, and return both that comparison and every raw answer so your assistant can write the final reply. It runs locally over standard input and output with no web server or open port, works across Claude Code, Codex, and OpenCode, and includes a full-screen terminal configurator for managing your council and keeping API keys out of config files.

Named for Imladris (Rivendell), seat of the Council of Elrond — where representatives of every free people gathered to weigh a hard decision together.

![Imladris Council](docs/images/Imladris%20Council.gif)

## Quick start

1. Install the `imladris` configurator and `imladris-mcp` server (requires Git and installs `uv` automatically when absent; on macOS/Linux it also installs Python 3.13 automatically when absent, while on Windows install Python 3.13 via `uv` beforehand if absent):

   ```bash
   # macOS / Linux
   curl -fsSL https://raw.githubusercontent.com/FeanorsCodeSL/imladris/main/scripts/install.sh | sh
   ```

   ```powershell
   # Windows
   irm https://raw.githubusercontent.com/FeanorsCodeSL/imladris/main/scripts/install.ps1 | iex
   ```

2. Run `imladris` to add your models, pick a judge, save your API keys in a restricted secrets file, and wire Claude Code, Codex, or OpenCode:

   ```bash
   imladris
   ```

   ![Imladris TUI dashboard](docs/images/tui-dashboard.svg)

3. In your coding assistant, run `/council` for a single deliberation or `/council-session` for a multi-turn discussion that remembers earlier turns locally. Run `imladris doctor` to inspect your setup without showing secrets, `imladris refresh-catalog` to refresh model metadata, or `imladris clear-sessions` to delete saved discussions.

4. Before you share a change, run `python scripts/docs/check_knowledge_base.py`. It must pass, and it fails when the documentation is incomplete or a link is broken. Full contributor setup and verification commands live in [Engineering](docs/specification/engineering/README.md).

## Map

- [What Imladris does, part by part](docs/specification/README.md)
- [What you can do with Imladris (user stories)](docs/specification/stories.md)
- [Find a document for what you need](docs/README.md)
- [The words Imladris uses](GLOSSARY.md)
- [Why it works the way it does](docs/adr/README.md)

## Project policies and license

- License: [MIT](LICENSE)
- Policies: [Security Policy](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Third-Party Notices](THIRD-PARTY-NOTICES.md)
