"""``dtk serve`` — the hosted detectkit platform (RFC 0001).

One process serving several projects behind a company MCP gateway. Phase 2
ships the read-only MCP endpoint over Streamable HTTP plus ``/health``; actions,
the audit log and the web app come in later phases. Every read goes through the
control layer (:mod:`detectkit.control`), the same seam ``dtk ui`` and stdio
``dtk mcp`` use.

- ``settings.py`` — :class:`ServeSettings` (flags + environment; the bearer from
  ``DTK_SERVE_MCP_TOKEN`` only).
- ``projects.py`` — open each project read-only into a
  :class:`~detectkit.control.registry.ProjectRegistry`; refuse local DuckDB state.
- ``mcp_app.py`` — the stateless FastMCP endpoint: ``list_projects`` + the 10 read
  tools, each with an optional ``project`` argument, bounded by ``tool_timeout``.
- ``app.py`` — the ASGI app: ``/health`` (no auth, no DB) and the bearer gate.
- ``server.py`` — :func:`run_serve`, Uvicorn.

Isolated like ``mcp/`` and ``semantic/``: the pipeline never imports it, and the
``[serve]`` extra (the MCP SDK and Uvicorn) is imported lazily.
"""
