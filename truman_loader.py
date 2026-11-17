#!/usr/bin/env python3
"""Load Truman ``model.json`` files without putting the whole file in a prompt.

The analyzer output is intentionally kept on disk.  This module produces a small,
deterministic index that an agent can use to decide which parts of the original
analysis and which source locations need to be read.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "truman-llm-v3"
SENTINEL = 0xDEADC0DE


# Full field semantics are maintained once, in prompts/truman_format.md.
KNOWN_FIELDS = {
    "device", "entries", "probe", "io", "id_table", "interrupt", "funcs", "ops",
    "unresolved_calls", "missing", "status", "schema_version", "value_scope", "write_value_format",
}


def _operation_digest(ops: Iterable[dict[str, Any]]) -> dict[str, Any]:
    accessors: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    rw: Counter[str] = Counter()
    unresolved_offsets = 0
    for item in ops:
        operation = item.get("operation")
        if not isinstance(operation, dict):
            continue
        accessor = str(operation.get("accessor", "unknown"))
        accessors[accessor] += 1
        kinds[str(operation.get("type", "unknown"))] += 1
        rw[str(operation.get("rw", "unknown"))] += 1
        offsets = operation.get("offsets", [])
        if SENTINEL in offsets or operation.get('offset_status') == 'unresolved':
            unresolved_offsets += 1
    return {
        "count": sum(accessors.values()),
        "accessors": dict(accessors),
        "types": dict(kinds),
        "rw": dict(rw),
        "unresolved_offset_count": unresolved_offsets,
    }


def build_summary(model: dict[str, Any], model_path: Path) -> dict[str, Any]:
    funcs = model.get("funcs") if isinstance(model.get("funcs"), dict) else {}
    ops = model.get("ops") if isinstance(model.get("ops"), list) else []
    unresolved = model.get("unresolved_calls") if isinstance(model.get("unresolved_calls"), list) else []
    return {
        "summary_version": 1,
        "model_path": str(model_path.resolve()),
        "schema_version": model.get("schema_version"),
        "device": model.get("device"),
        "status": model.get("status"),
        "probe": model.get("probe", []),
        "interrupt": model.get("interrupt"),
        "id_table": model.get("id_table"),
        "io": model.get("io", []),
        "missing": model.get("missing", []),
        "limits": {"value_scope": model.get("value_scope"), "write_value_format": model.get("write_value_format")},
        "counts": {"entries": len(model.get("entries", [])), "functions": len(funcs), "operations": len(ops), "unresolved_calls": len(unresolved)},
        "probe_sources": {name: funcs.get(name, {}).get("source") for name in model.get("probe", [])},
        "operation_digest": _operation_digest(ops),
        "probe_unresolved_calls": [x for x in unresolved if x.get("function") in model.get("probe", [])],
        "retrieval": "Use analysis(section=function,key=name) for CFG; section=site,key=sNN for records; other sections are paged raw records. All omitted data remain queryable.",
        "unknown_top_level_fields": sorted(set(model) - KNOWN_FIELDS),
    }

#静态分析加载成summary流程，如果要改动原始提示词结果可以修改
def load_summary(model_path: str | Path) -> dict[str, Any]:
    path = Path(model_path)
    with path.open(encoding="utf-8") as stream:
        model = json.load(stream)
    if model.get("schema_version") != SCHEMA:
        raise ValueError(f"Unsupported schema {model.get('schema_version')!r}; expected {SCHEMA!r}")
    return build_summary(model, path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    summary = load_summary(args.model)
    content = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content, encoding="utf-8")
        print(args.output)
    else:
        print(content, end='')


if __name__ == "__main__":
    main()
