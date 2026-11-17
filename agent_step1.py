#!/usr/bin/env python3
"""Claude Agent SDK structure phase; run with python -m new_devgen.agent_step1."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path

try:
    from .evidence import EvidenceStore
    from .truman_loader import load_summary
    from .prompt_builder import compose
except ImportError:  # direct ``python new_devgen/agent_step1.py`` convenience
    from evidence import EvidenceStore
    from truman_loader import load_summary
    from prompt_builder import compose

HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = Path('/home/eely/Truman_new/truman-work/linux-7.3.1-analysis')
TEMPLATE = HERE / 'prompts/pci_template.txt'
STATIC_SLOTS = {'HeadFile', 'Related_Config_Info', 'Other_Addition_Info_Defin',
                'VENDOR_ID', 'DEVICE_ID', 'CLASS_ID'}


def dump(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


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
        model = model or 'deepseek-v4-pro'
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

"""第一，检查 Agent 输出是否符合预期格式和 Phase 1 的限制。   第二，将允许的替换内容写入模板。"""
def render_result(result: dict, template: str, device: str) -> tuple[str, dict]:
    """Apply only static-slot patches; unknowns and later-stage slots survive."""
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
    template = template.replace('`DRIVER_NAME`', device)
    remaining = sorted(set(re.findall(r'#([A-Za-z_]+)#', template)) - {'PLACEHOLDER'})
    validation = {'template_structure_preserved': True, 'remaining_placeholders': remaining,
                  'static_slots_unfilled': sorted(STATIC_SLOTS - seen),
                  'compiled': False, 'probe_verified': False,
                  'note': 'Structural validation only; evidence truth and C semantics still require review/build/runtime validation.'}
    if result['status'] == 'ok' and (result['unresolved'] or validation['static_slots_unfilled']):
        raise ValueError('status=ok contradicts unresolved/static slots')
    return template, validation


def prepare(args):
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


def save_result(out: Path, device: str, result: dict, code: str, meta: dict):
    """Publish validated output only; no conversation or evidence-body copies."""
    out.mkdir(parents=True, exist_ok=True)
    dump(out / 'result.json', result)
    (out / f'{device}_pci.c').write_text(code)
    dump(out / 'run.json', meta)
    (out / 'failure.json').unlink(missing_ok=True)


async def execute(args, out: Path, workspace: Path, model: dict, system: str,
                  prompt: str, template: str, meta: dict) -> int:
    from claude_agent_sdk import ClaudeAgentOptions, AssistantMessage, ResultMessage, query
    #store 包装成mcp为agent提供工具 charts为允许模型查询的总共字符数上限
    store = EvidenceStore(model, args.source_root, args.evidence_chars, record_audit=False)
    env, selected_model = agent_env(args.env_file, args.provider, args.model)
    env['CLAUDE_CONFIG_DIR'] = str(workspace / 'sdk')
    meta.update(state='running', model=selected_model,
                started_at=datetime.now(timezone.utc).isoformat())
    """agent调用的工具列表,analysis从完整 model.json 中按需检索 Truman 的分析结果;read_source读取 Linux 驱动的原始源码;search_source在指定源码范围内搜索符号"""
    options = ClaudeAgentOptions(
        #tools为空没有启用cc自带的工具
        tools=[], allowed_tools=['mcp__evidence__analysis', 'mcp__evidence__read_source', 'mcp__evidence__search_source'],
        mcp_servers={'evidence': store.sdk_server()}, strict_mcp_config=True,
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
                    for block in message.content:
                        if hasattr(block, 'name'):
                            print(f'tool: {block.name}', flush=True)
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
                    evidence_chars=store.used_chars, tool_calls=store.calls)
        save_result(out, args.driver, result, code, meta)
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


class _timeout_compat:
    """Python 3.10 equivalent used by the preinstalled venv."""
    def __init__(self, seconds):
        self.seconds = seconds
    async def __aenter__(self):
        self.task = asyncio.current_task()
        self.handle = asyncio.get_running_loop().call_later(self.seconds, self.task.cancel)
    async def __aexit__(self, typ, value, tb):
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
    args = p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_-]*', args.driver):
        p.error('driver must be a directory basename')
    if min(args.max_turns, args.timeout, args.evidence_chars) <= 0:
        p.error('limits must be positive')
    try:
        model, system, prompt, template, meta = prepare(args)
        if args.prepare:
            print(f"Input check passed: {args.driver}, user prompt {len(prompt)} characters, "
                  f"system {len(system)} characters. No API call or files written.")
            return
        out = HERE / 'results' / args.driver / 'step1'
        # SDK transient sessions stay under new_devgen and are removed on exit.
        with TemporaryDirectory(prefix='.step1-', dir=HERE) as tmp:
            code = asyncio.run(execute(args, out, Path(tmp), model, system, prompt, template, meta))
        raise SystemExit(code)
    except (ValueError, OSError) as exc:
        p.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
