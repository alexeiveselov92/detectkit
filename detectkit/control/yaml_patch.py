"""Small, verified text edits to metric YAML — so a proposal's diff stays readable.

Re-emitting a whole metric file through ``yaml.safe_dump`` drops every comment and
reorders keys, so a one-field change would review as a rewrite of the file. For
the narrow edits the platform makes itself (today: ``alerting[].suppress_until``)
this module edits the **text** at the positions PyYAML's composer reports, then
**verifies** the result: it must parse to exactly the original data with the
intended change applied. When the shape is unusual (flow-style blocks, anchors)
and the verification fails, it falls back to a full re-emit — correct, just a
noisier diff — so the edit itself is never wrong.
"""

from __future__ import annotations

import copy
from typing import Any

import yaml

from detectkit.config.metric_io import unwrap_metric_mapping


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _alerting_items(root: yaml.Node) -> list[yaml.MappingNode] | None:
    """The ``alerting`` list's mapping nodes (through the nested ``metric:`` form)."""
    if not isinstance(root, yaml.MappingNode):
        return None
    mapping = root
    for key, value in root.value:
        if getattr(key, "value", None) == "metric" and isinstance(value, yaml.MappingNode):
            mapping = value
            break
    for key, value in mapping.value:
        if getattr(key, "value", None) == "alerting":
            if not isinstance(value, yaml.SequenceNode) or value.flow_style:
                return None
            items = [v for v in value.value if isinstance(v, yaml.MappingNode)]
            if len(items) != len(value.value) or any(i.flow_style for i in items):
                return None
            return items
    return []


def _last_leaf(node: yaml.Node) -> yaml.Node | None:
    """The node whose end is the last text of *node* (``None``: can't patch safely)."""
    if isinstance(node, yaml.ScalarNode):
        return None if node.style in ("|", ">") else node  # block scalars end a line late
    if isinstance(node, yaml.SequenceNode | yaml.MappingNode):
        if node.flow_style:
            return node
        if not node.value:
            return None
        tail = node.value[-1]
        return _last_leaf(tail[1] if isinstance(tail, tuple) else tail)
    return None


def _text_patch(text: str, value: str) -> str | None:
    root = yaml.compose(text)
    if root is None:
        return None
    items = _alerting_items(root)
    if not items:
        return None
    # (offset, end, replacement) edits, applied back to front
    edits: list[tuple[int, int, str]] = []
    for item in items:
        if not item.value:
            return None
        existing = next(
            ((k, v) for k, v in item.value if getattr(k, "value", None) == "suppress_until"), None
        )
        if existing is not None:
            node = existing[1]
            if not isinstance(node, yaml.ScalarNode):
                return None
            edits.append((node.start_mark.index, node.end_mark.index, _quoted(value)))
            continue
        first_key = item.value[0][0]
        indent = " " * first_key.start_mark.column
        # after the last key/value pair whose text ends cleanly on a line (a block
        # scalar like `template: |` ends a line late, so step back over it)
        last = next((leaf for _k, v in reversed(item.value) if (leaf := _last_leaf(v))), None)
        if last is None:
            return None
        # after the whole physical line, so a trailing comment stays where it is
        eol = text.find("\n", last.end_mark.index)
        at = len(text) if eol == -1 else eol
        edits.append((at, at, f"\n{indent}suppress_until: {_quoted(value)}"))
    out = text
    for start, end, replacement in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:start] + replacement + out[end:]
    return out


def _expected(data: dict[str, Any], value: str) -> dict[str, Any]:
    want = copy.deepcopy(data)
    for block in unwrap_metric_mapping(want).get("alerting") or []:
        if isinstance(block, dict):
            block["suppress_until"] = value
    return want


def set_suppress_until(text: str, value: str) -> tuple[str, bool]:
    """Set ``suppress_until`` on every alerting block; return ``(new_text, kept_layout)``.

    ``kept_layout`` is ``False`` when the verified text edit wasn't possible and the
    file was re-emitted (comments dropped). Raises ``ValueError`` when the metric
    has no alerting blocks.
    """
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("metric YAML must be a mapping")
    blocks = unwrap_metric_mapping(data).get("alerting") or []
    if not blocks:
        raise ValueError("the metric has no alerting blocks to suppress")
    want = _expected(data, value)
    try:
        patched = _text_patch(text, value)
    except yaml.YAMLError:
        patched = None
    if patched is not None:
        try:
            if yaml.safe_load(patched) == want:
                return (patched if patched.endswith("\n") else patched + "\n"), True
        except yaml.YAMLError:
            pass
    return block_dump(want), False


def block_dump(data: Any) -> str:
    """Re-emit *data* as YAML (key order kept), multi-line strings as ``|`` blocks."""
    return yaml.dump(data, Dumper=_BlockDumper, sort_keys=False, allow_unicode=True)


class _BlockDumper(yaml.SafeDumper):
    """Safe dumper writing multi-line strings (SQL, templates) as ``|`` blocks."""


def _str_representer(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_BlockDumper.add_representer(str, _str_representer)
