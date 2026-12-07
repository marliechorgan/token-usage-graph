"""token-usage-graph — count every token your AI coding tools have logged on this machine.

The package is a few independent pieces:

``census``      scan local logs (Claude Code, Codex, Cline family, Goose, Aider, Gemini CLI, OpenCode, Continue)
``usage_api``   pull account-side usage from the Anthropic and OpenAI admin APIs
``exports``     estimate chat-product usage from a data export
``pricing``     dated list prices, one entry per model per effective date, each with a source
``chart``       render one monthly chart from any combination of the above, by source, tool or model
``report``      scan and chart in one command

Every module runs standalone (``python3 src/token_usage_graph/census.py``) and imports cleanly. Only ``chart``
needs a third-party package (matplotlib); the rest are standard library.
"""

__version__ = "2.0.0"
__all__ = ["__version__"]
