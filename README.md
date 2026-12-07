# gemini-web-tui

Textual terminal client for the Gemini web app (`gemini_tui`), synced with web history
via isolated browser-cookie probing, plus an egress-guarded official Gemini API client.

## Installation

Install into the rolling `uv` Python environment (Layer 2):

```bash
# Recommended (single-source MaCtrl plugin):
mactrl plugin add github:niuyuanzhao/gemini-web-tui@main
mactrl sync

# Standalone install directly from GitHub via uv (sibling MaCtrl packages are not on PyPI,
# so they are installed alongside from GitHub):
# This package needs dependency overrides (MaCtrl applies them automatically):
printf '%s\n' 'pydantic>=2.13,<3' 'orjson>=3.12,<4' > overrides.txt
uv pip install --overrides overrides.txt \
    "mactrl-core @ git+https://github.com/niuyuanzhao/mactrl-core.git@main" \
    "git+https://github.com/niuyuanzhao/gemini-web-tui.git@main"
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
