detectkit monitors time-series metrics for anomalies. A project is a folder with
`detectkit_project.yml`, `profiles.yml` (database connections and alert channels) and
`metrics/*.yml` (one metric each: a SQL query, an interval, detectors, alerting). The
`dtk` CLI runs every metric through load → detect → alert and keeps its state in
`_dtk_*` tables in the state database.

This server is read-only. It answers in detectkit's own terms (metric status, replayed
alerts, detections, anomaly events, labeled incidents) and serves the detectkit guides
for the installed version, so they always match the `dtk` you run.

- Before answering anything detailed about configuration or commands, call
  `list_guides`, then `get_guide(topic)` (or `get_guide(topic, section)` for one part),
  or `search_guides(query)`. Don't guess field names, defaults or flags.
- For a task, follow its workflow guide: `workflow/setup-project` (connect the
  database), `workflow/new-metric`, `workflow/tune` (hands-on, in the browser),
  `workflow/autotune` (automatic), `workflow/feedback` (report a bug upstream).
- Check a metric YAML with `validate_metric(yaml_text)` before writing it.
- Change files with your own tools and run the pipeline with the `dtk` CLI; this
  server writes nothing. Never edit `_dtk_*` tables by hand.
- `dtk run`, `dtk autotune` and `dtk clean` exit 0 on success, 1 on failure (also when a
  selector matches nothing), 2 on a usage error.
- With no project open, the data tools answer an error and the guides still work: help
  the user create one with `dtk init <name>`, then restart this server with
  `--project-dir`.
