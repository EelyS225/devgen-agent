#!/usr/bin/env python3
"""从原始静态分析提取 probe 可达的完整调用关系及节点，供 probe 失败后修复。

默认输入 new_staticAnalyze/amdxdna/model.json，输出该分析目录下的 summary。
示例：python extract_step4_summary.py new_staticAnalyze/aic94xx/model.json

probe_call_chains 从 probe 向下记录所有函数名分支，不重复展开递归函数；
recursive_calls 保留被截断的递归调用边及站点（若存在）。
funcs 保留可达函数完整 CFG，site_id 是原始记录中调用该函数的全部已知站点。
ops 保留可达函数内部的所有原始节点，unresolved_calls 保留相关未解析调用。
io、id_table 从原始结果提取。unavailable_funcs 包含筛选说明和 functions 数组，
仅列出无函数体目标中名称含 read/write 的函数，供按需核查潜在读写行为。
普通内核 API 不逐项展开；不根据名称推断实际访问类型或间接调用目标。
全部输出删除 source.directory 和 region_status，其他已提取字段保持原样。
"""

import argparse
import json
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

try:
    from .extract_mmio_reads import clean_read_node, direct_callee, format_summary
except ImportError:
    from extract_mmio_reads import clean_read_node, direct_callee, format_summary


def probe_call_chains(
    roots: list[str], callees: dict[str, set[str]],
) -> tuple[list[dict[str, Any]], set[tuple[str, str]]]:
    """迭代枚举 probe 到各叶子的函数名链，递归边保留但不无限展开。"""
    chains: set[tuple[str, ...]] = set()
    recursive_edges: set[tuple[str, str]] = set()
    for root in roots:
        pending = [(root, (root,), frozenset((root,)))]
        while pending:
            current, chain, visited = pending.pop()
            children = callees.get(current, set())
            recursive_edges.update((current, child) for child in children & visited)
            available = children - visited
            if not available:
                chains.add(chain)
            else:
                for child in sorted(available, reverse=True):
                    pending.append((child, chain + (child,), visited | {child}))
    return [{"functions": list(chain)} for chain in sorted(chains)], recursive_edges


def extract_summary(model: dict[str, Any]) -> dict[str, Any]:
    """以 probe 为根求调用可达闭包，收集完整函数、ops 和相关未解析调用。"""
    funcs, ops = model["funcs"], model["ops"]
    if not isinstance(funcs, dict) or not isinstance(ops, list):
        raise ValueError("输入格式错误：funcs 必须为对象，ops 必须为数组")
    roots = model.get("probe", [])
    if isinstance(roots, str):
        roots = [roots]
    if not isinstance(roots, list) or not roots or not all(isinstance(n, str) and n for n in roots):
        raise ValueError("输入必须包含非空 probe 函数名数组或函数名字符串")
    roots = list(dict.fromkeys(roots))
    missing_roots = [name for name in roots if name not in funcs]
    if missing_roots:
        raise ValueError(f"probe 函数在 funcs 中不存在：{', '.join(missing_roots)}")

    site_owners: dict[str, set[str]] = defaultdict(set)
    function_sites: dict[str, set[str]] = defaultdict(set)
    for name, func in funcs.items():
        for node in func.get("paths", []):
            for site in node.get("sites", []):
                site_owners[site].add(name)
                function_sites[name].add(site)

    incoming: dict[str, list[str]] = defaultdict(list)
    callees: dict[str, set[str]] = defaultdict(set)
    edges: list[dict[str, str]] = []
    edge_keys: set[tuple[str, str, str]] = set()
    for op in ops:
        target = direct_callee(op, all_operations=True)
        if not target:
            continue
        site = op["site_id"]
        incoming[target].append(site)
        for owner in sorted(site_owners.get(site, ())):
            callees[owner].add(target)
            edge_key = (owner, target, site)
            if edge_key not in edge_keys:
                edge_keys.add(edge_key)
                edges.append({"caller": owner, "callee": target, "site_id": site})

    reachable: set[str] = set(roots)
    pending = deque(roots)
    while pending:
        name = pending.popleft()
        for target in sorted(callees.get(name, ())):
            if target not in reachable:
                reachable.add(target)
                pending.append(target)
    selected_sites = {site for name in reachable for site in function_sites.get(name, ())}
    chains, recursive_edges = probe_call_chains(roots, callees)

    result = {"device": model["device"]} if "device" in model else {}
    for key in ("io", "id_table"):
        if key in model:
            result[key] = model[key]
    result["probe"] = roots
    result["probe_call_chains"] = chains
    if recursive_edges:
        result["recursive_calls"] = [
            edge for edge in edges
            if edge["caller"] in reachable and (edge["caller"], edge["callee"]) in recursive_edges
        ]
    result["funcs"] = {
        name: {**func, "site_id": list(dict.fromkeys(incoming[name]))}
        for name, func in funcs.items() if name in reachable
    }
    result["ops"] = [op for op in ops if op.get("site_id") in selected_sites]
    result["unresolved_calls"] = [
        record for record in model.get("unresolved_calls", [])
        if record.get("function") in reachable or record.get("site_id") in selected_sites
    ]
    result["unavailable_funcs"] = {
        "description": (
            "静态分析不会继续展开被识别为内核 API 或定义位于最终 .bc 之外的函数。"
            "本列表仅保留 probe 可达、原始 funcs 中无函数体且名称包含 read 或 write 的目标"
            "（不区分大小写）；其他无函数体目标不在此列表中展示。"
            "优先关注这些函数是否涉及静态分析未识别的 MMIO 读写，必要时查询 Linux 源码。"
            "名称仅作为读写线索，不证明它属于 MMIO，也可能是 PCI 配置空间或普通内存操作。"
            "普通内核 API 默认无需逐项关注或展开，仅在与当前 probe 故障直接相关时查询。"
            "调用链和 ops 保持完整，unresolved_calls 中的相关未解析调用仍然保留。"
        ),
        "functions": sorted(
            name for name in reachable - funcs.keys()
            if "read" in name.casefold() or "write" in name.casefold()
        ),
    }
    return clean_read_node(result)


def main() -> None:
    """读取原始 model.json 并输出 Step4 probe 修复摘要。"""
    analysis_dir = Path(__file__).resolve().parent / "new_staticAnalyze"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", type=Path, default=analysis_dir / "amdxdna" / "model.json")
    parser.add_argument("--output", type=Path, help="默认 new_staticAnalyze/summary/<输入父目录名>_step4_summary.json")
    args = parser.parse_args()
    output = args.output or analysis_dir / "summary" / f"{args.model.resolve().parent.name}_step4_summary.json"
    if output.resolve() == args.model.resolve():
        parser.error("输出文件不能覆盖输入 model.json")
    try:
        result = extract_summary(json.loads(args.model.read_text(encoding="utf-8")))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(format_summary(result) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(1, f"提取失败：{exc}\n")
    for key in ("probe_call_chains", "funcs", "ops", "unresolved_calls"):
        print(f"{key}: {len(result[key])}")
    print(f"unavailable_funcs (read/write candidates): {len(result['unavailable_funcs']['functions'])}")
    print(f"Output: {output.resolve()}")


if __name__ == "__main__":
    main()
