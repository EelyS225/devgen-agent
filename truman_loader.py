#!/usr/bin/env python3
"""Load Truman model.json and build stage-specific evidence summaries in memory."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

try:
    from .extract_mmio_reads import extract_summary as extract_step2_summary
    from .extract_step4_summary import extract_summary as extract_probe_summary
except ImportError:
    from extract_mmio_reads import extract_summary as extract_step2_summary
    from extract_step4_summary import extract_summary as extract_probe_summary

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


def _build_summary_full(model: dict[str, Any], model_path: Path, stage: str) -> dict[str, Any]:
    """Build the broad analysis view used by the later modeling stages.

    The complete model remains available to :class:`EvidenceStore`; this view is
    only used where a later stage needs a compact index in its prompt.  Keeping
    it separate from ``build_summary_step1`` is intentional: the structure stage
    must not pay for function/operation details that it cannot use yet.
    """
    funcs = model.get("funcs") if isinstance(model.get("funcs"), dict) else {}
    ops = model.get("ops") if isinstance(model.get("ops"), list) else []
    unresolved = model.get("unresolved_calls") if isinstance(model.get("unresolved_calls"), list) else []
    return {
        "summary_version": 1,
        "summary_stage": stage,
        "model_path": str(model_path.resolve()),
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
        "retrieval": "analysis(section=function,key=exact_name) returns one complete function/CFG; section=site,key=exact_site_id returns owner name and one ops OR unresolved_calls object. No offset/limit for exact lookups. Other sections use optional substring key and offset/limit pagination. All omitted data remain queryable.",
        "unknown_top_level_fields": sorted(set(model) - KNOWN_FIELDS),
    }


def build_summary_step1(model: dict[str, Any], model_path: Path) -> dict[str, Any]:
    """Build the minimal structure-stage summary.

    The initial context supplies only PCI identity and BAR/I/O evidence. Function CFGs,
    operation records, unresolved calls and their derived counts are deliberately
    omitted; the evidence server still keeps the complete model available when a
    missing identity or BAR fact must be checked.
    """
    return {
        "device": model.get("device"),
        "id_table": model.get("id_table"),
        "io": model.get("io", []),
    }


def build_summary_step2(model: dict[str, Any], model_path: Path) -> dict[str, Any]:
    """在内存中提取行为建模证据；model_path 保留统一阶段接口，不读写摘要文件。"""
    return extract_step2_summary(model)


def build_summary_step3(model: dict[str, Any], model_path: Path) -> dict[str, Any]:
    """Build the repair-stage summary; kept separate from the structure view."""
    return _build_summary_full(model, model_path, "step3")


def build_summary_step4(model: dict[str, Any], model_path: Path) -> dict[str, Any]:
    """封装 probe 修复摘要；本接口只提取证据，不执行 QEMU 或修复会话。"""
    return extract_probe_summary(model)


#静态分析加载成summary流程，如果要改动原始提示词结果可以修改
def load_summary(model_path: str | Path) -> dict[str, Any]:
    path = Path(model_path)
    with path.open(encoding="utf-8") as stream:
        model = json.load(stream)
    if model.get("schema_version") != SCHEMA:
        raise ValueError(f"Unsupported schema {model.get('schema_version')!r}; expected {SCHEMA!r}")
    return build_summary_step1(model, path)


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
