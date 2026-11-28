"""Project-level monitoring cockpit for detectkit (``dtk ui``).

A localhost web UI over the already-persisted ``_dtk_*`` tables: an overview of
every selected metric's alerting behavior (how often alerts fire, per metric /
per tag / per ``metrics/`` folder), a per-metric detail view (the existing HTML
report in an iframe), a pipeline control panel that drives the existing CLI
commands (``dtk run`` / ``dtk autotune`` / ``dtk unlock`` as subprocesses,
``dtk tune`` launched per metric), and metric management — creating, editing
and deleting metric YAML files from a browser editor.

``dtk ui`` is a *superstructure over existing dtk commands*: the server itself
never runs the pipeline in-process and takes no pipeline lock — spawned ``dtk
run`` subprocesses take their own lock exactly as if run from the terminal.
Alert counts are replayed from stored detections via the pure
``AlertOrchestrator.replay`` (the same seam ``dtk run --report`` uses), so the
numbers match what the pipeline would actually have alerted.

- ``server.py`` — ``build_ui_server`` / ``serve_ui``: routes and token auth.
  A door over the control layer (``detectkit.control``): every handler calls a
  query or an action on the session's ``ProjectHandle``, whose lock serializes
  DB-touching requests. The overview builder, the job registry and the
  metric-file seam live there too, shared with ``dtk mcp``.
- ``html.py`` — ``render_ui_html``: inlines the committed ``assets/ui.js``
  renderer bundle + the boot payload into one self-contained page.
"""
