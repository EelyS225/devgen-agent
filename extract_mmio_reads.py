#!/usr/bin/env python3
"""从静态分析 JSON 提取 MMIO 读、写、所有上游函数 CFG 和 read 命名候选。

默认读取 new_staticAnalyze/amdxdna/model.json，输出该分析目录下的 summary。
示例：
    python extract_mmio_reads.py
    python extract_mmio_reads.py new_staticAnalyze/aic94xx/model.json

开头输出 device、原始 probe，不输出 schema_version/summary_type。
输出 mmio_read、funcs、candidate_read 和最后的 mmio_write；两个读节点集合按
site_id 互斥。读写节点删除 source.directory 和 region_status，其余字段保持原样。
funcs 保留命中函数的完整 paths（包括分支、循环、其他站点），不裁剪 CFG；
每个 paths 节点横向写成一行，其他站点详情按所属函数查 Linux 源码。
funcs.<函数名>.site_id 是原始 ops 中调用此函数的全部已知站点，不是函数内部站点。
mmio_read_chains 使用函数名表示调用链，保留不可继续延伸的最长链及各条分支，
mmio_read_sites 关联该链途经函数内的 MMIO 读节点。被长链包含的连续子链不重复输出。
递归链不重复展开同一函数，截断的递归调用边另存 recursive_calls（若存在）。
仅沿 callee.name 或 MMIO 读节点原始 LLVM 表达式中确认的直接调用追溯，
不推测间接调用目标，不将 operation.accessor 名称本身作为调用证据。
"""

import argparse
import json
import re
from collections import defaultdict, deque
from pathlib import Path
from typing import Any


def is_mmio_read(op: dict[str, Any]) -> bool:
    """识别 type=MMIO/rw=R，以及直接使用 MMIOread 类型标记的节点。"""
    operation = op.get("operation", {})
    if isinstance(operation, str):
        return operation.casefold() == "mmioread"
    kind = str(operation.get("type", "")).casefold()
    return kind == "mmioread" or (
        kind == "mmio" and str(operation.get("rw", "")).casefold() == "r"
    )


def is_read_candidate(op: dict[str, Any]) -> bool:
    """按调用名或 I/O accessor 名筛选包含 read 的原始 ops 项。"""
    names = [op.get("callee", {}).get("name", "")]
    operation = op.get("operation", {})
    if isinstance(operation, dict):
        names.append(operation.get("accessor", ""))
    return any("read" in str(name).casefold() for name in names)


def is_mmio_write(op: dict[str, Any]) -> bool:
    """识别静态分析明确标记为 MMIO 写的节点。"""
    operation = op.get("operation", {})
    if not isinstance(operation, dict):
        return False
    return (
        str(operation.get("type", "")).casefold() == "mmio"
        and str(operation.get("rw", "")).casefold() == "w"
    )


def clean_read_node(value: Any, *, in_source: bool = False) -> Any:
    """复制读写节点，递归删除 region_status 和 source 对象中的 directory。"""
    if isinstance(value, dict):
        return {
            key: clean_read_node(item, in_source=key == "source")
            for key, item in value.items()
            if key != "region_status" and not (in_source and key == "directory")
        }
    if isinstance(value, list):
        return [clean_read_node(item, in_source=in_source) for item in value]
    return value


def direct_callee(op: dict[str, Any], *, all_operations: bool = False) -> str | None:
    """恢复明确的直接调用；默认仅补充 MMIO 读，Step4 可补充全部操作。"""
    name = op.get("callee", {}).get("name")
    if name:
        return name
    if not all_operations and not is_mmio_read(op):
        return None
    source = op.get("source", {})
    expression = source.get("expression", "") if isinstance(source, dict) else ""
    match = re.search(
        r'\b(?:call|invoke|callbr)\b[^@\n]*@(?:"([^"]+)"|([-\w.$]+))\s*\(',
        expression,
    )
    # 内联汇编的 accessor 只是访问器标记，不表示又调用了一个同名函数。
    if match is None or re.search(r"\basm\b", match.group(0).split("@", 1)[0]):
        return None
    return match.group(1) or match.group(2)


def extract_call_chains(
    callers: dict[str, set[str]], read_sites: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """枚举无重复函数的上游链，保留最长连续链；独立记录遇到的递归边。"""
    chains: set[tuple[str, ...]] = set()
    recursive_edges: set[tuple[str, str]] = set()
    for reader in sorted(read_sites):
        pending = [(reader, (reader,), frozenset((reader,)))]
        while pending:
            current, reverse_path, visited = pending.pop()
            parents = callers.get(current, set())
            recursive_edges.update((parent, current) for parent in parents & visited)
            available = parents - visited
            if not available:
                chains.add(tuple(reversed(reverse_path)))
            else:
                for parent in sorted(available, reverse=True):
                    pending.append((parent, reverse_path + (parent,), visited | {parent}))

    # 仅删除完整连续子链；经不同分支到同一终点的链即使较短也保留。
    maximal: list[tuple[str, ...]] = []
    for chain in sorted(chains, key=lambda item: (-len(item), item)):
        if any(
            longer[start:start + len(chain)] == chain
            for longer in maximal
            for start in range(len(longer) - len(chain) + 1)
        ):
            continue
        maximal.append(chain)

    records = [
        {
            "functions": list(chain),
            "mmio_read_sites": list(dict.fromkeys(
                site for name in chain for site in read_sites.get(name, ())
            )),
        }
        for chain in sorted(maximal)
    ]
    recursive_calls = [
        {"caller": caller, "callee": callee}
        for caller, callee in sorted(recursive_edges)
    ]
    return records, recursive_calls


def extract_summary(model: dict[str, Any]) -> dict[str, Any]:
    """建立站点归属和反向调用图，以迭代遍历求全部上游函数的闭包。"""
    ops = model["ops"]
    funcs = model["funcs"]
    if not isinstance(ops, list) or not isinstance(funcs, dict):
        raise ValueError("输入格式错误：ops 必须为数组，funcs 必须为对象")

    # site_id 是全局站点标识；cN 等 CFG 节点 id 只在本函数有效。
    site_owners: dict[str, set[str]] = defaultdict(set)
    for name, func in funcs.items():
        for node in func.get("paths", []):
            for site_id in node.get("sites", []):
                site_owners[site_id].add(name)

    # 调用点属于 caller，callee.name 指向被调用函数，构成 callee -> callers。
    callers: dict[str, set[str]] = defaultdict(set)
    function_sites: dict[str, list[str]] = defaultdict(list)
    for op in ops:
        callee_name = direct_callee(op)
        if callee_name in funcs:
            function_sites[callee_name].append(op["site_id"])
            callers[callee_name].update(site_owners.get(op.get("site_id"), ()))

    mmio_ops = [op for op in ops if is_mmio_read(op)]
    read_sites: dict[str, list[str]] = defaultdict(list)
    for op in mmio_ops:
        for name in sorted(site_owners.get(op.get("site_id"), ())):
            read_sites[name].append(op["site_id"])
    selected = set(read_sites)

    # 每个函数只入队一次，支持自递归、互递归及任意深度的调用链。
    pending = deque(selected)
    while pending:
        callee_name = pending.popleft()
        for caller_name in callers.get(callee_name, ()):
            if caller_name not in selected:
                selected.add(caller_name)
                pending.append(caller_name)

    # 按站点排除已经收录的 MMIO 读，保留输入顺序，不修改原始 model。
    mmio_sites = {op["site_id"] for op in mmio_ops}
    result = {key: model[key] for key in ("device", "probe") if key in model}
    result["mmio_read"] = [clean_read_node(op) for op in mmio_ops]
    chains, recursive_calls = extract_call_chains(callers, read_sites)
    result["mmio_read_chains"] = chains
    if recursive_calls:
        result["recursive_calls"] = recursive_calls
    result["funcs"] = {
        name: {**func, "site_id": list(dict.fromkeys(function_sites[name]))}
        for name, func in funcs.items() if name in selected
    }
    result["candidate_read"] = [
        clean_read_node(op) for op in ops
        if op.get("site_id") not in mmio_sites and is_read_candidate(op)
    ]
    # 写节点不参与调用链提取，放在结果最后，仅提供确定的 MMIO 写证据。
    result["mmio_write"] = [clean_read_node(op) for op in ops if is_mmio_write(op)]
    return result


def format_summary(value: Any, path: tuple[str, ...] = (), level: int = 0) -> str:
    """输出缩进 JSON；paths 每个节点单行，调用链及站点数组也横向排列。"""
    indent = "  " * level
    child_indent = "  " * (level + 1)
    if isinstance(value, dict) and value:
        fields = [
            child_indent + json.dumps(key, ensure_ascii=False) + ": "
            + format_summary(item, path + (key,), level + 1)
            for key, item in value.items()
        ]
        return "{\n" + ",\n".join(fields) + "\n" + indent + "}"
    if isinstance(value, list) and value:
        if path and path[-1] in {"functions", "mmio_read_sites", "site_id"}:
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        compact = len(path) == 3 and path[0] == "funcs" and path[2] == "paths"
        items = [
            child_indent + (
                json.dumps(item, ensure_ascii=False, separators=(",", ":"))
                if compact else format_summary(item, path + (str(index),), level + 1)
            )
            for index, item in enumerate(value)
        ]
        return "[\n" + ",\n".join(items) + "\n" + indent + "]"
    return json.dumps(value, ensure_ascii=False)


def main() -> None:
    """读取原始分析，将读节点、调用链和完整 CFG 保存到指定输出文件。"""
    analysis_dir = Path(__file__).resolve().parent / "new_staticAnalyze"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "model", nargs="?", type=Path, default=analysis_dir / "amdxdna" / "model.json",
        help="静态分析 JSON 路径，默认 new_staticAnalyze/amdxdna/model.json",
    )
    parser.add_argument("--output", type=Path, help="输出文件路径，默认 new_staticAnalyze/summary/<输入父目录名>_step2_summary.json")
    args = parser.parse_args()
    output = args.output or analysis_dir / "summary" / f"{args.model.resolve().parent.name}_step2_summary.json"
    if output.resolve() == args.model.resolve():
        parser.error("输出文件不能覆盖输入 model.json")

    try:
        model = json.loads(args.model.read_text(encoding="utf-8"))
        result = extract_summary(model)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(format_summary(result) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(1, f"提取失败：{exc}\n")

    print(f"MMIO read ops: {len(result['mmio_read'])}")
    print(f"Maximal MMIO read call chains: {len(result['mmio_read_chains'])}")
    print(f"Functions (including all callers): {len(result['funcs'])}")
    print(f"Read candidate ops: {len(result['candidate_read'])}")
    print(f"MMIO write ops: {len(result['mmio_write'])}")
    print(f"Output: {output.resolve()}")


if __name__ == "__main__":
    main()
