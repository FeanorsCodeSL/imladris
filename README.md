# Imladris

<a href="https://feanorscode.com/en#imladris"><img src="docs/images/card.png" alt="Imladris. A council of AIs for hard questions." width="100%"></a>

**Ask several AI models the same question and see where they disagree.**

[![CI](https://github.com/FeanorsCodeSL/imladris/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FeanorsCodeSL/imladris/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/FeanorsCodeSL/imladris?label=release)](https://github.com/FeanorsCodeSL/imladris/releases/latest)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Imladris lets **Claude Code, Codex, and OpenCode** ask several language models the same question. A judge model compares their answers and flags disagreements, missing evidence, and blind spots. Your assistant gets both the comparison and the original answers so it can write the final response.

For example, ask the council to review a database migration. One model might spot a locking problem while another finds a gap in the rollback plan. You can inspect each answer, even if the judge fails.

Imladris runs locally as a Model Context Protocol (MCP) server over standard input and output. It opens no listening port. You choose which OpenAI-compatible providers receive your questions.

Named for Imladris (Rivendell), home of the Council of Elrond.

![Imladris Council](docs/images/Imladris%20Council.gif)

## Install v0.1.0

You need Git and access to at least one local or hosted model. Start with a copy of the tagged source so you can inspect the installer before running it.

```sh
git clone --branch v0.1.0 --depth 1 https://github.com/FeanorsCodeSL/imladris.git
cd imladris
```

Run the command for your platform from that directory. Both installers set up `uv` and Python 3.13 if needed, replace any existing Imladris installation managed by `uv`, and check that `imladris --help` works.

**macOS and Linux**

```sh
IMLADRIS_SOURCE="$PWD" sh ./scripts/install.sh
```

**Windows PowerShell**

```powershell
.\scripts\install.ps1 -Source .
```

## Ask your first question

1. Open a new terminal and run `imladris`. Add your models, assign panel members and a judge, and select the coding assistant you want to connect.
2. Run `imladris doctor` to check the model list, which providers are off your network, and whether your assistant is connected.
3. Restart the assistant and ask it to use the `imladris` tool. If your assistant exposes MCP prompts, use `/council` for one question or `/council-session` for follow-ups.

> Use Imladris to review this migration plan. Where could it block writes, and what should we verify before rolling back?

![Imladris terminal configurator showing the model roster and roles](docs/images/tui-dashboard.svg)

**Before sharing sensitive material**, check the panel and judge destinations. Hosted providers receive prompt data and may charge for each call. Sessions save history locally and send prior turns to the selected panel on follow-ups. See [how the local-only preset works](docs/specification/configuration/presets-and-egress.md).

## Documentation and support

- [How Imladris works](docs/specification/README.md) · [User stories](docs/specification/stories.md) · [Documentation index](docs/README.md) · [Glossary](GLOSSARY.md)
- [Report a bug or suggest a feature](https://github.com/FeanorsCodeSL/imladris/issues/new/choose) · [Report a vulnerability privately](SECURITY.md)
- [Contribute](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Third-party notices](THIRD-PARTY-NOTICES.md)
