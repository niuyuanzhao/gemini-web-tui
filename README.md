# gemini-web-tui

Textual terminal client for the Gemini web app (`gemini_tui`), synced with web history
via isolated browser-cookie probing, plus an egress-guarded official Gemini API client.

## Installation

Install into the rolling `uv` Python environment (Layer 2):

```bash
# Recommended (single-source MaCtrl plugin):
mactrl plugin add github:niuyuanzhao/gemini-web-tui@main
mactrl sync

# Standalone install directly from GitHub via uv:
uv pip install "git+https://github.com/niuyuanzhao/gemini-web-tui.git@main"
```

Install the macOS bootstrapper & TCC anchor (Layer 1) via Homebrew:

```bash
brew tap niuyuanzhao/mactrl && brew install mactrl
```

## CLI

```bash
gemini-tui --wrapper-manifest
```

## Testing

```bash
pytest
```
