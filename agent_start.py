#!/usr/bin/env python3
"""QEMU PCI modeling, compile repair and real guest/probe verification agent."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path

try:
    from .evidence import EvidenceStore, RepairWorkspace, ProbeRepairWorkspace
    from .truman_loader import load_summary, build_summary_step2, build_summary_step4, SCHEMA
    from .prompt_builder import compose, compose_step2, compose_step3, compose_step4, LEGACY
    from .run_qemu.run_qemu import add_probe_arguments, preflight as probe_preflight
except ImportError:  # direct ``python new_devgen/agent_start.py`` convenience
    from evidence import EvidenceStore, RepairWorkspace, ProbeRepairWorkspace
    from truman_loader import load_summary, build_summary_step2, build_summary_step4, SCHEMA
    from prompt_builder import compose, compose_step2, compose_step3, compose_step4, LEGACY
    from run_qemu.run_qemu import add_probe_arguments, preflight as probe_preflight

HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = Path('/home/eely/Truman_new/truman-work/linux-7.3.1-analysis')
TEMPLATE = HERE / 'prompts/pci_template.txt'
STATIC_SLOTS = {'HeadFile', 'Related_Config_Info', 'Other_Addition_Info_Defin',
                'VENDOR_ID', 'DEVICE_ID', 'CLASS_ID'}
REQUIRED_STATIC_SLOTS = {'VENDOR_ID', 'DEVICE_ID'}


def dump(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def log_tool_calls(message, stage: str):
    """按收到的模型消息展示工具组和消息ID，不将工具次数冒充 SDK turns。"""
    names = [block.name for block in message.content if hasattr(block, 'name')]
    if names:
        identity = getattr(message, 'message_id', None)
        reference = f' message={identity}' if identity else ''
        print(f'{stage}{reference} tool_calls={len(names)}: ' + ', '.join(names), flush=True)


def agent_env(env_file: Path, provider: str, model: str | None) -> tuple[dict, str | None]:
    # Keep secrets out of run metadata/prompt; do not modify the parent environment.
    values = dict(os.environ)
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, val = line.split('=', 1)
                values.setdefault(key.strip(), val.strip().strip('\"').strip("'"))
    env = {k: v for k, v in values.items() if k.startswith('ANTHROPIC_')}
    if provider == 'deepseek':
        key = values.get('DEEPSEEK_API_KEY')
        if not key:
            raise ValueError('DEEPSEEK_API_KEY missing; configure env or --env-file')
        env.update(ANTHROPIC_BASE_URL='https://api.deepseek.com/anthropic',
                   ANTHROPIC_API_KEY=key, ANTHROPIC_AUTH_TOKEN='')
        model = model or 'deepseek-flash'
    else:
        model = model or values.get('ANTHROPIC_MODEL')
    return env, model


def parse_result(raw: str) -> dict:
    raw = raw.strip()
    blocks = re.findall(r'```(?:json)?\s*\n(.*?)\n```', raw, flags=re.S)
    if blocks:
        if len(blocks) != 1:
            raise ValueError('Ambiguous response: multiple fenced blocks')
        raw = blocks[0]
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value

def bar_metadata_complete(facts: list) -> bool:
    """Check that one confirmed BAR list has concrete, unique indices/types/sizes."""
    records = [fact for fact in facts if fact.get('item') == 'bars']
    if len(records) != 1 or records[0].get('confidence') != 'confirmed':
        return False
    bars = records[0].get('value')
    if not isinstance(bars, list):
        return False
    indices = set()
    for bar in bars:
        if not isinstance(bar, dict):
            return False
        index, kind, size = bar.get('index'), bar.get('type'), bar.get('size')
        if (type(index) is not int or not 0 <= index <= 5 or index in indices
                or kind not in ('MMIO', 'PIO') or type(size) is not int
                or size <= 0 or size & (size - 1) != 0):
            return False
        indices.add(index)
    return True


def render_bar_initializers(bars: list, device: str) -> str:
    """将已校验的 BAR facts 转成元数据初始化，交给模板现有循环注册。"""
    lines = ['/* Initialize confirmed BAR metadata from step1 facts. */',
             's->num_bars = 0;']
    for bar in sorted(bars, key=lambda item: item['index']):
        index = bar['index']
        lines.extend([
            f's->bar_info[s->num_bars].index = {index};',
            f's->bar_info[s->num_bars].type = BAR_TYPE_{bar["type"]};',
            f's->bar_info[s->num_bars].size = 0x{bar["size"]:x};',
            's->bar_info[s->num_bars].name = ' + json.dumps(f'{device}-bar{index}') + ';',
            's->bar_info[s->num_bars].sparse = false;',
            's->num_bars++;',
        ])
    return '\n    '.join(lines)


"""第一，检查 Agent 输出是否符合预期格式和 Phase 1 的限制。   第二，将允许的替换内容写入模板。"""
def render_result(result: dict, template: str, device: str) -> tuple[str, dict]:
    """填静态槽和确认的 BAR 表，保留未知项及后续阶段的运行时槽。"""
    if result.get('status') not in ('ok', 'partial', 'blocked'):
        raise ValueError('Invalid status')
    for key in ('replacements', 'facts', 'unresolved', 'next_steps'):
        if not isinstance(result.get(key), list):
            raise ValueError(f'{key} must be an array')
    seen = set()
    for entry in result['replacements']:
        slot, value = entry.get('placeholder'), entry.get('value')
        if slot not in STATIC_SLOTS or slot in seen or not isinstance(value, str):
            raise ValueError(f'Invalid/duplicate static placeholder {slot!r}')
        if not entry.get('evidence') or not all(isinstance(x, str) and x for x in entry['evidence']):
            raise ValueError(f'{slot} requires evidence references')
        if re.search(r'#[A-Za-z_]+#|0xDEADC0DE|3735929054', value, re.I):
            raise ValueError(f'{slot} contains an unresolved marker')
        if slot in ('VENDOR_ID', 'DEVICE_ID', 'CLASS_ID') and not re.fullmatch(r'0x[0-9a-fA-F]{1,4}|[0-9]{1,5}', value):
            raise ValueError(f'{slot} must be a concrete 16-bit number')
        if slot in ('VENDOR_ID', 'DEVICE_ID', 'CLASS_ID') and int(value, 16 if value.startswith('0x') else 10) > 65535:
            raise ValueError(f'{slot} out of range')
        if any(word in value for word in ('pci_register_bar(', 'memory_region_init_', 'msi_init(', 'msix_init(', 'pci_set_dma', 'TYPE_PCIBASE_DEVICE')):
            raise ValueError(f'Runtime/template mutation in {slot}')
        template = template.replace(f'#{slot}#', value)
        seen.add(slot)
    for fact in result['facts']:
        if not isinstance(fact, dict) or not fact.get('evidence') or fact.get('confidence') not in ('confirmed', 'inferred', 'unknown'):
            raise ValueError('Every fact needs evidence and confidence')
    for item in result['unresolved']:
        if not isinstance(item, dict) or not all(item.get(k) for k in ('item', 'reason', 'next_lookup')):
            raise ValueError('Unresolved items require item/reason/next_lookup')
    bars_complete = bar_metadata_complete(result['facts'])
    if bars_complete:
        # Keep Field_Init_Real for step2's other state initialization; only add BAR data.
        if template.count('#Field_Init_Real#') != 1:
            raise ValueError('Template must contain one Field_Init_Real slot for BAR metadata')
        bars = next(fact['value'] for fact in result['facts'] if fact['item'] == 'bars')
        template = template.replace('#Field_Init_Real#',
            render_bar_initializers(bars, device) + '\n\n    #Field_Init_Real#')
    template = template.replace('`DRIVER_NAME`', device)
    remaining = sorted(set(re.findall(r'#([A-Za-z_]+)#', template)) - {'PLACEHOLDER'})
    validation = {'template_structure_preserved': True, 'remaining_placeholders': remaining,
                  'static_slots_unfilled': sorted(STATIC_SLOTS - seen),
                  'required_static_slots_unfilled': sorted(REQUIRED_STATIC_SLOTS - seen),
                  'bar_metadata_complete': bars_complete, 'bar_metadata_rendered': bars_complete,
                  'compiled': False, 'probe_verified': False,
                  'note': 'Structural validation only; evidence truth and C semantics still require review/build/runtime validation.'}
    if result['status'] == 'ok' and (result['unresolved'] or validation['required_static_slots_unfilled']
                                   or not validation['bar_metadata_complete']):
        raise ValueError('status=ok requires resolved PCI IDs and complete BAR metadata')
    return template, validation


def prepare(args):
    # Standalone Step3 needs only existing C, template and diagnostics, never model.json.
    # Step4 loads its static summary only when a real failure needs a repair session.
    if args.stage in ('step3', 'step4'):
        return {}, '', '', args.template.read_text(), {'driver': args.driver}
    #加载全部静态分析结果到model
    model_path = args.analysis_dir.resolve() / args.driver / 'model.json'
    model = json.loads(model_path.read_text())
    if model.get('device') != args.driver:
        raise ValueError('Driver name differs from model.device')
    #load将model提取为一个让模型读取的摘要
    summary = load_summary(model_path)
    template = args.template.read_text()
    #组合系统提示词，包括摘要，模板，linux路径，以及/prompts下这个阶段要加入的会解析
    system, prompt, manifest, _ = compose(summary, template, args.source_root.resolve())
    #meta记录建模过程中的实验信息，本身不参与建模
    meta = {'driver': args.driver, 'model_path': str(model_path),
            'model_sha256': hashlib.sha256(model_path.read_bytes()).hexdigest(),
            'template_sha256': hashlib.sha256(args.template.read_bytes()).hexdigest(),
            'source_root': str(args.source_root.resolve()), 'prompt_chars': len(prompt),
            'input_model_bytes': model_path.stat().st_size,
            'max_turns': args.max_turns, 'evidence_char_budget': args.evidence_chars,
            'provider': args.provider, 'state': 'prepared', 'compiled': False, 'probe_verified': False}
    meta.update(mode='prepare' if args.prepare else 'agent', prompt_version=manifest['version'],
                system_prompt_chars=len(system))
    run_path = model_path.with_name('run.json')
    if run_path.exists():
        provenance = json.loads(run_path.read_text())
        if provenance.get('model_sha256') and provenance['model_sha256'] != meta['model_sha256']:
            raise ValueError('model.json hash differs from analyzer run.json')
    meta['prompt_sources'] = manifest['sources']
    return model, system, prompt, template, meta


async def execute(args, out: Path, workspace: Path, model: dict, system: str,
                  prompt: str, template: str, meta: dict) -> int:
    from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, ResultMessage, query
    #store 包装成mcp为agent提供工具 charts为允许模型查询的总共字符数上限
    store = EvidenceStore(model, args.source_root, args.evidence_chars, record_audit=False)
    env, selected_model = agent_env(args.env_file, args.provider, args.model)
    env['CLAUDE_CONFIG_DIR'] = str(workspace / 'sdk')
    meta.update(state='running', model=selected_model,
                started_at=datetime.now(timezone.utc).isoformat())
    """step1 直接使用已提供的 id_table/io；read_source/search_source 仅补源码缺口。"""
    options = ClaudeAgentOptions(
        #tools为空没有启用cc自带的工具
        tools=[], allowed_tools=['mcp__evidence__read_source', 'mcp__evidence__search_source'],
        mcp_servers={'evidence': store.sdk_server(include_analysis=False)}, strict_mcp_config=True,
        permission_mode='bypassPermissions', setting_sources=[], system_prompt=system,
        cwd=str(workspace), env=env, model=selected_model, max_turns=args.max_turns,
        max_budget_usd=args.max_budget_usd,
    )
    final = None
    try:
        async with asyncio.timeout(args.timeout) if hasattr(asyncio, 'timeout') else _timeout_compat(args.timeout):
            """"启动一轮agent,prompt:本次任务的提示词。options:之前配置好的模型、工具、权限、工作目录、最大轮数等.下面在打印用到的工具等信息"""
            async for message in query(prompt=prompt, options=options):
                if isinstance(message, AssistantMessage):
                    log_tool_calls(message, 'step1')
                elif isinstance(message, ResultMessage):
                    #ResultMessage为模型最终结果
                    final = message
        if final is None:
            raise ValueError('SDK stream ended without ResultMessage')
        meta['sdk'] = {key: getattr(final, key, None) for key in
                       ('subtype', 'is_error', 'num_turns', 'duration_ms', 'usage', 'total_cost_usd')}
        if final.is_error or final.subtype != 'success':
            raise ValueError(f'Agent incomplete: {final.subtype}')
        #parse_result解析模型最终输出   render_result校验并生成.c文件
        result = parse_result(final.result or '')
        code, validation = render_result(result, template, args.driver)
        meta.update(state='completed', result_status=result['status'], validation=validation,
                    evidence_chars=store.used_chars, tool_calls=store.calls,
                    evidence_dedup=store.stats())
        save_code_result(out, args.driver, code, meta, result)
        print(f'Saved step1 result: {out}', flush=True)
        return 0
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        dump(out / 'failure.json', {'state': 'failed', 'driver': args.driver,
             'error': f'{type(exc).__name__}: {exc}', 'time': datetime.now(timezone.utc).isoformat(),
             'evidence_chars': store.used_chars, 'tool_calls': store.calls, 'sdk': meta.get('sdk'),
             'note': 'Previous successful result, if any, remains unchanged.'})
        print(f'Run failed: {type(exc).__name__}: {exc}', flush=True)
        return 1


def compile_entry(args, code_path: Path, database_dir: Path) -> dict:
    """为候选代码复用真实 QEMU 编译参数，临时数据库不进入最终结果。"""
    database = args.qemu_build.resolve() / 'compile_commands.json'
    rows = json.loads(database.read_text())
    entry = next((row for row in rows if row['file'].endswith('/hw/misc/edu.c')), None)
    if entry is None:
        raise ValueError('QEMU compile database lacks hw/misc/edu.c; configure x86_64-softmmu with EDU')
    argv = entry.get('arguments') or shlex.split(entry['command'])
    source = Path(entry['directory']) / entry['file']
    updated = []
    skip = False
    for token in argv:
        if skip:
            skip = False
            continue
        if token in ('-o', '-MF', '-MT', '-MQ'):
            skip = True
            continue
        if token in ('-MD', '-MMD', '-MP'):
            continue
        if not token.startswith('-') and (Path(entry['directory']) / token).resolve() == source.resolve():
            token = str(code_path.resolve())
        updated.append(token)
    result = {'directory': entry['directory'], 'file': str(code_path.resolve()), 'arguments': updated}
    dump(database_dir / 'compile_commands.json', [result])
    return result


async def check_clangd(args, path: Path, workspace: Path) -> dict:
    """执行 clangd 检查并返回诊断和代码哈希，不运行设备或 guest。"""
    compile_entry(args, path, workspace)
    proc = await asyncio.create_subprocess_exec(args.clangd, '--check=' + str(path.resolve()),
        '--compile-commands-dir=' + str(workspace), '--background-index=false', '--clang-tidy=false',
        cwd=str(args.qemu_build.resolve()),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError('clangd check timed out')
    output = (stdout + stderr).decode(errors='replace')
    complete = re.search(r'All checks completed, (\d+) errors', output)
    errors = [line for line in output.splitlines() if line.startswith('E[') or 'error:' in line]
    passed = proc.returncode == 0 and complete is not None and int(complete[1]) == 0 and not errors
    return {'passed': passed, 'returncode': proc.returncode, 'errors': int(complete[1]) if complete else None,
            'diagnostics': errors or ([] if passed else output.splitlines()[-20:]),
            'clangd': args.clangd, 'compile_database': str(args.qemu_build / 'compile_commands.json'),
            'code_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'probe_verified': False}


def c_code_view(code: str, keep_literals: bool = False) -> str:
    """屏蔽 C 注释及可选字符串/字符字面量，保留换行，避免文本内容干扰结构检查。"""
    tokens = r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*'

    def mask(match: re.Match) -> str:
        """以空白屏蔽整个 token；保留字面量时不把其中的注释标记当作注释。"""
        value = match[0]
        if keep_literals and value[0] in ('"', "'"):
            return value
        return re.sub(r'[^\n]', ' ', value)

    return re.sub(tokens, mask, code, flags=re.S)


def validate_step2(code: str, driver: str, template: str | None = None,
                   preserve_existing: bool = False) -> str:
    """Step3/Step4 候选结构约束；Step4 可沿用历史 BAR 回调，Step2 不调用。"""
    if not isinstance(code, str) or not code.strip():
        raise ValueError('step2 requires complete code')
    # Comments and literals can describe placeholders/APIs without executing them.
    executable = c_code_view(code)
    if re.search(r'#[A-Za-z_][A-Za-z_0-9]*#|`DRIVER_NAME`|\bpci_set_dma(?:_mask)?\s*\(', executable):
        raise ValueError('Unfilled placeholder or prohibited QEMU API')
    # Match the actual directive, allowing spacing/comments but not commented decoys.
    identities = re.findall(r'^[ \t]*#[ \t]*define[ \t]+TYPE_PCIBASE_DEVICE\b([^\n]*)',
                            c_code_view(code, keep_literals=True), flags=re.M)
    if len(identities) != 1 or identities[0].strip() != json.dumps(f'{driver}_pci'):
        raise ValueError('TYPE_PCIBASE_DEVICE changed')
    if code.lstrip().startswith(('{', '```')) or '```' in executable:
        raise ValueError('code must contain C source, without nested JSON or Markdown')
    baseline = c_code_view(TEMPLATE.read_text() if template is None else template)
    functions = set(re.findall(r'\b(pcibase_\w+)\s*\([^;{}]*\)\s*\{', baseline))
    for name in functions:
        if not re.search(r'\b' + re.escape(name) + r'\s*\([^;{}]*\)\s*\{', executable):
            raise ValueError(f'Missing template function {name}')
    required = [
            ('PCIBaseState', r'\bstruct\s+PCIBaseState\s*\{'),
            ('BARInfo', r'\bBARInfo\b'),
            ('TypeInfo', r'\bTypeInfo\s+\w+\s*='),
            ('type_init', r'\btype_init\s*\(\s*pcibase_register_types\s*\)')]
    if preserve_existing:
        # Historical devices can already dispatch per BAR. Preserve their working
        # hooks/ops instead of renaming them just to satisfy the current template.
        ops = re.findall(r'\bMemoryRegionOps\s+(\w+)\s*=', baseline)
        required.extend((name, r'\bMemoryRegionOps\s+' + re.escape(name) + r'\s*=') for name in ops)
    else:
        required.extend((('MMIO ops', r'\bMemoryRegionOps\s+pcibase_mmio_ops\s*='),
                         ('PIO ops', r'\bMemoryRegionOps\s+pcibase_pio_ops\s*=')))
    for label, pattern in required:
        if not re.search(pattern, executable):
            raise ValueError(f'Missing required PCI template structure or registration: {label}')
    return code


def save_code_result(out: Path, device: str, code: str, meta: dict, result: dict | None = None):
    """保存阶段 C 和运行信息；仅 Step1 可额外保留其结构结果。"""
    out.mkdir(parents=True, exist_ok=True)
    (out / f'{device}_pci.c').write_text(code)
    dump(out / 'run.json', meta)
    if result is not None:
        dump(out / 'result.json', result)
    else:
        (out / 'result.json').unlink(missing_ok=True)
    (out / 'failure.json').unlink(missing_ok=True)


async def execute_step2(args, base: Path, workspace: Path, model: dict) -> int:
    """执行一次行为建模会话；语法检查和修复交给独立 step3。"""
    from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, ResultMessage, query
    step1_dir, out = base / 'step1', base / 'step2'
    store = EvidenceStore(model, args.source_root, args.step2_evidence_chars)
    metrics = []
    validation = None
    try:
        input_code = (step1_dir / f'{args.driver}_pci.c').read_text()
        summary = build_summary_step2(model, args.analysis_dir / args.driver / 'model.json')
        system, prompt = compose_step2(input_code, args.source_root,
                                       summary, args.step2_evidence_chars, args.template.read_text())
        env, selected_model = agent_env(args.env_file, args.provider, args.model)
        env['CLAUDE_CONFIG_DIR'] = str(workspace / 'step2-sdk')
        options = ClaudeAgentOptions(tools=[], allowed_tools=[
            'mcp__evidence__read_source', 'mcp__evidence__search_source'],
            mcp_servers={'evidence': store.sdk_server(include_analysis=False)}, strict_mcp_config=True,
            permission_mode='bypassPermissions', setting_sources=[], system_prompt=system,
            cwd=str(workspace), env=env, model=selected_model, max_turns=args.step2_turns,
            max_budget_usd=args.max_budget_usd)
        final = None
        async with asyncio.timeout(args.step2_timeout) if hasattr(asyncio, 'timeout') else _timeout_compat(args.step2_timeout):
            async for message in query(prompt=prompt, options=options):
                if isinstance(message, AssistantMessage):
                    log_tool_calls(message, 'step2')
                elif isinstance(message, ResultMessage):
                    final = message
        if final is None or final.is_error or final.subtype != 'success':
            raise ValueError(f'step2 incomplete: {getattr(final, "subtype", "no result")}')
        metrics.append({key: getattr(final, key, None) for key in ('num_turns', 'duration_ms', 'usage', 'total_cost_usd')})
        result = parse_result(final.result or '')
        code = result['code']
        if not isinstance(code, str) or not code.strip():
            raise ValueError('step2 response has no nonempty code string to extract')
        meta = {'state': 'completed', 'stage': 'step2', 'driver': args.driver, 'model': selected_model,
            'prompt_version': 'step2-code-only-handoff-v11', 'syntax_checked': False, 'probe_verified': False,
            'structure_checked': False,
            'linked_build_verified': False, 'sessions': metrics,
            'prompt_chars': len(prompt), 'system_prompt_chars': len(system),
            'summary_chars': len(json.dumps(summary, ensure_ascii=False, separators=(',', ':'))),
            'evidence_chars': store.used_chars, 'tool_calls': store.calls,
            'evidence_dedup': {'linux': store.stats()},
            'prompt_sources': {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (
                LEGACY / 'step2.txt', LEGACY / 'system.txt', LEGACY / 'two_examples.txt',
                HERE / 'prompts/step2_agent.md', HERE / 'prompts/static_summary/step2.md',
                HERE / 'prompts/template_rules.md', args.template,
                HERE / 'prompt_builder.py', HERE / 'truman_loader.py', HERE / 'extract_mmio_reads.py')},
            'step1_sha256': hashlib.sha256(input_code.encode()).hexdigest(),
            'analysis_sha256': hashlib.sha256((args.analysis_dir / args.driver / 'model.json').read_bytes()).hexdigest()}
        save_code_result(out, args.driver, code, meta)
        print(f'Saved step2 (syntax check pending step3): {out}', flush=True)
        return 0
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        dump(out / 'failure.json', {'state': 'failed', 'error': str(exc), 'validation': validation,
                                   'sessions': metrics, 'probe_verified': False})
        print(f'Step2 failed: {exc}', flush=True)
        return 1


async def execute_step3(args, base: Path, workspace: Path) -> int:
    """先检查上一版代码，仅有错误时启动一个能自行编辑/检查的修复会话。"""
    from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, ResultMessage, query
    previous, out = base / 'step2', base / 'step3'
    store = EvidenceStore({}, args.source_root, args.step3_evidence_chars)
    validation = None
    repair = None
    metrics = []
    try:
        original = (previous / f'{args.driver}_pci.c').read_text()
        candidate = workspace / f'{args.driver}_pci.c'
        candidate.write_text(original)
        validation = await check_clangd(args, candidate, workspace)
        initial = validation
        repair_report = {'repairs': [], 'needed_sources': []}
        selected_model = None
        if not validation['passed']:
            # The preceding artifact is the C file; only failure diagnostics accompany it.
            failure_path = out / 'failure.json'
            failure_records = {}
            if failure_path.exists():
                last_failure = json.loads(failure_path.read_text())
                failure_records['previous_step3_attempt'] = {key: last_failure[key] for key in (
                    'state', 'error', 'validation', 'input_code_sha256') if key in last_failure}
            system, prompt = compose_step3(original, validation,
                                           args.source_root, args.driver, failure_records, args.template.read_text())
            env, selected_model = agent_env(args.env_file, args.provider, args.model)
            env['CLAUDE_CONFIG_DIR'] = str(workspace / 'step3-sdk')

            async def checker():
                """每个 MCP 修复调用都检查当前临时候选文件。"""
                return await check_clangd(args, candidate, workspace)

            def validator(code):
                """候选补丁必须继续满足行为输出结构与设备类型约束。"""
                validate_step2(code, args.driver, original)

            repair = RepairWorkspace(candidate, checker, validator, args.step3_checks)
            options = ClaudeAgentOptions(tools=[], allowed_tools=[
                'mcp__evidence__read_source', 'mcp__evidence__search_source',
                'mcp__repair__repair_check'],
                mcp_servers={'evidence': store.sdk_server(include_analysis=False), 'repair': repair.sdk_server()}, strict_mcp_config=True,
                permission_mode='bypassPermissions', setting_sources=[], system_prompt=system,
                cwd=str(workspace), env=env, model=selected_model, max_turns=args.step3_turns,
                max_budget_usd=args.max_budget_usd)
            final = None
            # Exactly one query: editing and repeated clangd checks happen through its MCP tool.
            async with asyncio.timeout(args.step3_timeout) if hasattr(asyncio, 'timeout') else _timeout_compat(args.step3_timeout):
                async for message in query(prompt=prompt, options=options):
                    if isinstance(message, AssistantMessage):
                        log_tool_calls(message, 'step3')
                    elif isinstance(message, ResultMessage):
                        final = message
            if final is None or final.is_error or final.subtype != 'success':
                raise ValueError(f'step3 incomplete: {getattr(final, "subtype", "no result")}')
            metrics.append({key: getattr(final, key, None) for key in ('num_turns', 'duration_ms', 'usage', 'total_cost_usd')})
            repair_report = parse_result(final.result or '')
            if repair_report.get('status') == 'blocked':
                reason = repair_report.get('blocked_reason') or 'Missing evidence or repair budget exhausted'
                raise ValueError(f'Step3 blocked: {reason}; needed_sources={repair_report.get("needed_sources", [])}')
            validation = repair.validation
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
            if (repair_report.get('status') != 'ok' or not validation or not validation['passed']
                    or validation.get('code_sha256') != digest or repair_report.get('code_sha256') != digest):
                raise ValueError('Step3 requires a successful tool check matching the final candidate hash')
            if not isinstance(repair_report.get('repairs'), list) or repair_report.get('needed_sources') != []:
                raise ValueError('Step3 must report repairs and no blocking missing sources')
        code = validate_step2(candidate.read_text(), args.driver, original)
        meta = {'state': 'completed', 'stage': 'step3', 'driver': args.driver, 'model': selected_model,
            'prompt_version': 'step3-diagnostics-only-v7', 'syntax_checked': True, 'probe_verified': False,
            'linked_build_verified': False, 'initial_validation': initial, 'validation': validation,
            'agent_calls': len(metrics), 'repair_checks': repair.checks if repair else 0,
            'sessions': metrics, 'previous_stage': 'step2',
            'compile_repairs': repair_report['repairs'],
            'previous_code_sha256': hashlib.sha256(original.encode()).hexdigest(),
            'prompt_sources': {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (
                LEGACY / 'step3.txt', LEGACY / 'system.txt',
                HERE / 'prompts/template_rules.md', args.template,
                HERE / 'prompts/evidence_retrieval.md', HERE / 'prompt_builder.py')},
            'evidence_dedup': {'linux': store.stats()}}
        save_code_result(out, args.driver, code, meta)
        print(f'Saved step3 (clangd passed): {out}', flush=True)
        return 0
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        dump(out / 'failure.json', {'state': 'failed', 'error': str(exc),
            'validation': (repair.validation or validation) if repair else validation, 'sessions': metrics,
            'input_code_sha256': hashlib.sha256(original.encode()).hexdigest() if 'original' in locals() else None,
            'probe_verified': False})
        print(f'Step3 failed: {exc}', flush=True)
        return 1


def probe_options(args, path: Path):
    """沿用 run_qemu 参数，只允许验证固定候选和明确的预期驱动。"""
    values = vars(args).copy()
    values.update(code=path, device=None, vendor_id=None, device_id=None, output=None,
                  prepare=False, build_only=False, transient=True,
                  pci_driver=args.pci_driver or args.driver,
                  module=args.module or args.pci_driver or args.driver)
    return argparse.Namespace(**values)


def probe_blocker(validation: dict) -> str | None:
    """仅将明确的宿主配置或缺模块证据判为阻塞，设备/启动失败交给 agent。"""
    if validation.get('failure_category') in ('configuration_error', 'build_busy', 'host_error', 'input_changed'):
        return validation.get('error') or validation['failure_category']
    commands = validation.get('diagnostics', {}).get('probe_commands.txt', {}).get('text', '')
    if re.search(r'modprobe:.*(?:FATAL|ERROR):.*Module\s+\S+\s+not found', commands, re.I):
        return 'Guest kernel module is missing: ' + commands.strip()[:1500]
    return None


async def check_probe(args, path: Path) -> dict:
    """异步复用真实 runner；取消时先让子进程恢复 Meson、关机和清理再返回。"""
    config = probe_options(args, path)
    argv = [sys.executable, str(HERE / 'run_qemu/run_qemu.py'), '--code', str(path), '--transient']
    for name in ('pci_driver', 'module', 'qemu_source', 'qemu_build', 'kernel', 'image', 'image_format',
                 'ssh_key', 'ssh_user', 'ssh_port', 'accel', 'memory', 'append', 'jobs',
                 'build_timeout', 'boot_timeout', 'probe_timeout', 'ssh_timeout'):
        argv.extend(['--' + name.replace('_', '-'), str(getattr(config, name))])
    proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    communication = asyncio.create_task(proc.communicate())
    cancelled = None
    try:
        stdout, stderr = await asyncio.shield(communication)
    except asyncio.CancelledError as exc:
        from anyio import CancelScope
        cancelled = exc
        if proc.returncode is None:
            try:
                proc.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        # The SDK also uses AnyIO cancel scopes; let the runner finish cleanup
        # even when its MCP request scope has already been cancelled.
        with CancelScope(shield=True):
            stdout, stderr = await communication
    try:
        validation = json.loads(stdout)
        if not isinstance(validation, dict):
            raise ValueError('Runner did not return a JSON object')
    except (ValueError, UnicodeDecodeError) as exc:
        validation = dict(state='failed', stage='runner', failure_category='host_error',
                          error=f'Runner exit={proc.returncode}: {exc}; ' + stderr.decode(errors='replace')[-4000:],
                          code_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          expected_driver=config.pci_driver, linked_build_verified=False, probe_verified=False)
    if 'final_driver' not in validation:
        # A failed reload can still collect a fresh binding in its finally block.
        binding = validation.get('diagnostics', {}).get('load.txt', {}).get('text', '')
        match = re.search(r'Kernel driver in use:\s*(\S+)', binding)
        validation['final_driver'] = match[1] if match else None
    validation['passed'] = bool(proc.returncode == 0 and validation.get('state') == 'completed'
        and validation.get('linked_build_verified') and validation.get('probe_verified')
        and validation.get('final_driver') == config.pci_driver
        and validation.get('code_sha256') == hashlib.sha256(path.read_bytes()).hexdigest())
    validation['blocked_reason'] = probe_blocker(validation)
    if cancelled:
        cancelled.validation = validation
        raise cancelled
    return validation


def publish_step4(out: Path, driver: str, code: str, meta: dict):
    """先准备完整 C/run.json，再替换目录；发布失败时恢复上一份成功产物。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.publish-step4-', dir=out.parent) as tmp:
        staged, backup = Path(tmp) / 'new', Path(tmp) / 'previous'
        save_code_result(staged, driver, code, meta)
        if out.exists():
            out.rename(backup)
        try:
            staged.rename(out)
        except BaseException:
            if backup.exists():
                backup.rename(out)
            raise


async def execute_step4(args, base: Path, workspace: Path) -> int:
    """初检成功直接发布；失败后仅在一个 agent 会话内修复、链接和验证绑定。"""
    out = base / 'step4'
    candidate = workspace / f'{args.driver}_pci.c'
    attempts, metrics = [], []
    repair = None
    store = None
    report = {'changes': [], 'needed_sources': [], 'blocked_reason': None}
    stage = 'input'
    selected_model = None
    agent_calls = 0
    original = None
    validation = None

    async def checker():
        """为每次候选保留带哈希的阶段、命令和失败日志，供会话内及最终排错。"""
        nonlocal validation, stage
        print(f'Step4 verification {len(attempts) + 1}: build/link QEMU and probe', flush=True)
        stage = 'verification'
        try:
            validation = await check_probe(args, candidate)
        except asyncio.CancelledError as exc:
            validation = getattr(exc, 'validation', None)
            if validation:
                attempts.append(validation)
            raise
        attempts.append(validation)
        validation['repair_checks_remaining'] = args.step4_checks - (repair.checks if repair else 0)
        print(f"Step4 check: stage={validation.get('stage')} passed={validation['passed']} "
              f"category={validation.get('failure_category')} driver={validation.get('final_driver')}", flush=True)
        return validation

    try:
        original = (base / 'step3' / f'{args.driver}_pci.c').read_text()
        template = args.template.read_text()
        if not original.strip():
            raise ValueError('Step4 requires a complete, nonempty Step3 C file')
        candidate.write_text(original)
        initial = await checker()
        if not initial['passed']:
            if initial['blocked_reason']:
                raise ValueError(initial['blocked_reason'])
            stage = 'static_summary'
            model_path = args.analysis_dir.resolve() / args.driver / 'model.json'
            model = json.loads(model_path.read_text())
            if model.get('device') != args.driver or model.get('schema_version') != SCHEMA:
                raise ValueError('Step4 requires matching model.device and supported static-analysis schema')
            summary = build_summary_step4(model, model_path)
            failures = {'current_attempt': initial}
            failure_path = out / 'failure.json'
            if failure_path.is_file():
                historical = json.loads(failure_path.read_text())
                failures['historical_attempt'] = {key: historical[key] for key in (
                    'stage', 'failure_category', 'error', 'input_code_sha256', 'validation', 'repair_report')
                    if key in historical}
            system, prompt = compose_step4(summary, original, failures, args.source_root.resolve(), template)
            prompt += (f'\n\nSESSION LIMITS\nAt most {args.step4_checks} repair_probe checks after the initial check; '
                       f'{args.step4_turns} SDK turns, {args.step4_timeout} seconds including tool execution. '
                       f'Linux source tool-response budget: {args.step4_evidence_chars} characters. '
                       'The supplied summary is outside this budget. Return blocked with the actual reason when exhausted.')
            store = EvidenceStore({}, args.source_root, args.step4_evidence_chars)
            stage = 'agent_setup'
            env, selected_model = agent_env(args.env_file, args.provider, args.model)
            env['CLAUDE_CONFIG_DIR'] = str(workspace / 'step4-sdk')
            env['MCP_TOOL_TIMEOUT'] = str(int(1000 * (args.build_timeout + args.boot_timeout
                                                   + args.probe_timeout + 15 * args.ssh_timeout + 120)))

            def validator(code):
                """每个补丁保持完整 PCI 模板结构、设备类型和已存在的实现。"""
                validate_step2(code, args.driver, original, preserve_existing=True)

            repair = ProbeRepairWorkspace(candidate, checker, validator, args.step4_checks)
            repair.validation = initial
            from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, ResultMessage, query
            options = ClaudeAgentOptions(tools=[], allowed_tools=[
                'mcp__evidence__read_source', 'mcp__evidence__search_source', 'mcp__repair__repair_probe'],
                mcp_servers={'evidence': store.sdk_server(include_analysis=False), 'repair': repair.sdk_server()},
                strict_mcp_config=True, permission_mode='bypassPermissions', setting_sources=[],
                system_prompt=system, cwd=str(workspace), env=env, model=selected_model,
                max_turns=args.step4_turns, max_budget_usd=args.max_budget_usd)
            final = None
            stage = 'agent'
            agent_calls = 1
            # One query only; every repair and real validation remains inside this session.
            async with asyncio.timeout(args.step4_timeout) if hasattr(asyncio, 'timeout') else _timeout_compat(args.step4_timeout):
                async for message in query(prompt=prompt, options=options):
                    if isinstance(message, AssistantMessage):
                        log_tool_calls(message, 'step4')
                    elif isinstance(message, ResultMessage):
                        final = message
            if final is not None:
                metrics.append({key: getattr(final, key, None) for key in
                    ('subtype', 'is_error', 'num_turns', 'duration_ms', 'usage', 'total_cost_usd')})
            stage = 'agent_result'
            if final is None or final.is_error or final.subtype != 'success':
                raise ValueError(f'Step4 incomplete: {getattr(final, "subtype", "no result")}')
            report = parse_result(final.result or '')
            if report.get('status') == 'blocked':
                raise ValueError(report.get('blocked_reason') or 'Step4 blocked without a reason')
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
            if (report.get('status') != 'ok' or not validation or not validation['passed']
                    or report.get('code_sha256') != digest or validation.get('code_sha256') != digest
                    or validation.get('final_driver') != (args.pci_driver or args.driver)):
                raise ValueError('Step4 requires real probe success for the final hash and expected driver')
            if not isinstance(report.get('changes'), list) or report.get('needed_sources') != [] or report.get('blocked_reason'):
                raise ValueError('Step4 must report changes and no blocking evidence or prerequisite')
        stage = 'publish'
        code = candidate.read_text()
        if repair:
            validate_step2(code, args.driver, original, preserve_existing=True)
        # Keep failed-attempt details only in failure.json; successful run metadata stays compact.
        checks = [{key: value for key, value in item.items() if key != 'diagnostics'} for item in attempts]
        meta = dict(state='completed', stage='step4', driver=args.driver, previous_stage='step3',
                    model=selected_model, prompt_version='step4-probe-repair-v1',
                    code_sha256=hashlib.sha256(candidate.read_bytes()).hexdigest(),
                    previous_code_sha256=hashlib.sha256(original.encode()).hexdigest(),
                    linked_build_verified=True, probe_verified=True, functional_verified=False,
                    expected_driver=args.pci_driver or args.driver, final_driver=validation['final_driver'],
                    initial_validation=checks[0], validation=checks[-1], attempts=checks,
                    agent_calls=agent_calls, repair_checks=repair.checks if repair else 0,
                    sessions=metrics, changes=report['changes'],
                    evidence_dedup=store.stats() if store else {},
                    prompt_sources={str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (
                        HERE / 'prompts/step4_agent.md', HERE / 'prompts/static_summary/step4.md',
                        HERE / 'prompts/template_rules.md', args.template, HERE / 'prompt_builder.py',
                        HERE / 'truman_loader.py', HERE / 'extract_step4_summary.py',
                        LEGACY / 'system.txt')})
        publish_step4(out, args.driver, code, meta)
        print(f'Saved step4 (real probe verified): {out}', flush=True)
        return 0
    except Exception as exc:
        out.mkdir(parents=True, exist_ok=True)
        candidate_digest = hashlib.sha256(candidate.read_bytes()).hexdigest() if candidate.is_file() else None
        dump(out / 'failure.json', dict(state='failed', stage=stage,
             failure_stage=validation.get('stage') if validation and not validation.get('passed') else stage,
             failure_category=validation.get('failure_category') if validation and not validation.get('passed') else stage,
             error=str(exc) or type(exc).__name__, validation=validation, attempts=attempts,
             repair_report=report, sessions=metrics, agent_calls=agent_calls,
             repair_checks=repair.checks if repair else 0,
             input_code_sha256=hashlib.sha256(original.encode()).hexdigest() if original is not None else None,
             candidate_code_sha256=candidate_digest,
             probe_verified=False, linked_build_verified=bool(validation and validation.get('linked_build_verified')
                 and candidate_digest and validation.get('code_sha256') == candidate_digest)))
        print(f'Step4 failed ({stage}): {str(exc) or type(exc).__name__}', flush=True)
        return 1


class _timeout_compat:
    """Python 3.10 equivalent used by the preinstalled venv."""
    def __init__(self, seconds):
        """保存 Python 3.10 兼容超时上下文的时限。"""
        self.seconds = seconds
    async def __aenter__(self):
        """安排到期取消当前会话任务。"""
        self.task = asyncio.current_task()
        self.handle = asyncio.get_running_loop().call_later(self.seconds, self.task.cancel)
    async def __aexit__(self, typ, value, tb):
        """清除计时器并将超时取消转换为明确错误。"""
        self.handle.cancel()
        if typ is asyncio.CancelledError:
            raise TimeoutError('Agent deadline exceeded')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('driver')
    p.add_argument('--analysis-dir', type=Path, default=HERE / 'new_staticAnalyze')
    p.add_argument('--source-root', type=Path, default=DEFAULT_SOURCE)
    p.add_argument('--template', type=Path, default=TEMPLATE)
    p.add_argument('--env-file', type=Path, default=HERE / 'new_staticAnalyze/.env')
    p.add_argument('--provider', choices=('deepseek', 'anthropic'), default='deepseek')
    p.add_argument('--model')
    p.add_argument('--max-turns', type=int, default=18)
    p.add_argument('--timeout', type=int, default=600)
    p.add_argument('--evidence-chars', type=int, default=90000)
    p.add_argument('--max-budget-usd', type=float)
    p.add_argument('--prepare', action='store_true')
    p.add_argument('--stage', choices=('step1', 'step2', 'step3', 'step4', 'all'), default='step1')
    p.add_argument('--case', default='', help='optional named example under results/<driver>')
    p.add_argument('--qemu-build', type=Path, default=HERE / '.qemu-build')
    p.add_argument('--clangd', default=shutil.which('clangd') or shutil.which('clangd-16') or 'clangd')
    p.add_argument('--step3-checks', type=int, default=6)
    p.add_argument('--step3-turns', type=int, default=25)
    p.add_argument('--step3-timeout', type=int, default=900)
    p.add_argument('--step3-evidence-chars', type=int, default=40000)
    p.add_argument('--step4-checks', type=int, default=6, help='Maximum repair/probe checks after the initial probe')
    p.add_argument('--step4-turns', type=int, default=35)
    p.add_argument('--step4-timeout', type=int, default=5400, help='One repair session deadline, including tool checks')
    p.add_argument('--step4-evidence-chars', type=int, default=90000)
    add_probe_arguments(p, include_build=False)
    p.add_argument('--step2-turns', type=int, default=65)
    p.add_argument('--step2-timeout', type=int, default=1500)
    p.add_argument('--step2-evidence-chars', type=int, default=120000)
    args = p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', args.driver):
        p.error('driver must be a directory basename')
    if args.case and not re.fullmatch(r'[A-Za-z0-9_-]+', args.case):
        p.error('case must be a directory basename')
    if min(args.max_turns, args.timeout, args.evidence_chars, args.step2_turns, args.step2_timeout, args.step2_evidence_chars,
           args.step3_checks, args.step3_turns, args.step3_timeout, args.step3_evidence_chars,
           args.step4_checks, args.step4_turns, args.step4_timeout, args.step4_evidence_chars) <= 0:
        p.error('limits must be positive')
    try:
        model, system, prompt, template, meta = prepare(args)
        if args.stage in ('step3', 'all'):
            if not (args.qemu_build / 'compile_commands.json').is_file():
                p.error('step3 requires configured QEMU compile_commands.json; use --qemu-build')
            if not shutil.which(args.clangd):
                p.error('clangd executable not found; use --clangd')
        if args.prepare:
            if args.stage == 'step4':
                base = HERE / 'results' / args.driver
                if args.case:
                    base /= args.case
                path = base / 'step3' / f'{args.driver}_pci.c'
                probe_preflight(probe_options(args, path))
                print(f'Step4 input check passed: {args.driver}; no build, guest, API call or files written. '
                      'Static summary is loaded only if probe fails and a repair session is needed.')
                return
            if args.stage == 'step3':
                print(f'Step3 input check passed: {args.driver}; no static analysis loaded, no API call or files written.')
                return
            print(f"Input check passed: {args.driver}, user prompt {len(prompt)} characters, "
                  f"system {len(system)} characters. No API call or files written.")
            return
        base = HERE / 'results' / args.driver
        if args.case:
            base /= args.case
        out = base / 'step1'
        # SDK transient sessions stay under new_devgen and are removed on exit.
        with TemporaryDirectory(prefix='.step1-', dir=HERE) as tmp:
            async def pipeline():
                """按 stage 顺序执行阶段，前一阶段失败时停止。"""
                if args.stage in ('step1', 'all'):
                    status = await execute(args, out, Path(tmp), model, system, prompt, template, meta)
                    if status:
                        return status
                if args.stage in ('step2', 'all'):
                    status = await execute_step2(args, base, Path(tmp), model)
                    if status:
                        return status
                if args.stage in ('step3', 'all'):
                    status = await execute_step3(args, base, Path(tmp))
                    if status:
                        return status
                if args.stage in ('step4', 'all'):
                    return await execute_step4(args, base, Path(tmp))
                return 0
            code = asyncio.run(pipeline())
        raise SystemExit(code)
    except (ValueError, OSError, RuntimeError) as exc:
        p.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
