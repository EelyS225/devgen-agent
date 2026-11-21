"""Bounded, read-only tools shared by the SDK agent and offline tests."""
from __future__ import annotations

import json
import inspect
import asyncio
import re
import subprocess
from pathlib import Path
from typing import Any


class RepairWorkspace:
    """在单次 agent 会话中维护候选代码，通过小补丁和真实 clangd 完成修复。"""

    def __init__(self, path: Path, checker, validator, max_checks: int):
        """注入宿主检查/校验函数；工具只能修改这一份临时候选文件。"""
        self.path, self.checker, self.validator = path, checker, validator
        self.max_checks = max_checks
        self.checks = 0
        self.validation = None
        self.lock = asyncio.Lock()

    async def repair_check(self, edits: list) -> dict:
        """原子应用精确替换后检查；同一会话保留失败候选以继续修复。"""
        async with self.lock:
            try:
                if getattr(self, 'stop_after_validation', False) and self.validation and (
                        self.validation.get('passed') or self.validation.get('blocked_reason')):
                    raise ValueError('Verification succeeded or a prerequisite is missing; stop and return the current hash/status')
                if self.checks >= self.max_checks:
                    raise ValueError('Check budget exhausted; return blocked, not success')
                if not isinstance(edits, list):
                    raise ValueError('edits must be an array')
                original = code = self.path.read_text()
                for edit in edits:
                    if not isinstance(edit, dict):
                        raise ValueError('Each edit must be an object; no edits applied')
                    old, new = edit.get('old'), edit.get('new')
                    if not isinstance(old, str) or not old or not isinstance(new, str) or code.count(old) != 1:
                        raise ValueError('Each old string must match exactly once; no edits applied')
                    code = code.replace(old, new, 1)
                for comment in re.findall(r'/\*.*?\*/|//[^\n]*', original, re.S):
                    if comment not in code:
                        raise ValueError('Existing comments must be preserved; no edits applied')
                self.validator(code)
                self.path.write_text(code)
                self.validation = None
                self.checks += 1
                self.validation = await self.checker()
                return {'content': [{'type': 'text', 'text': json.dumps(self.validation)}]}
            except (ValueError, OSError, RuntimeError, asyncio.TimeoutError) as exc:
                return {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]}

    def sdk_server(self):
        """注册唯一候选编辑/检查工具，不暴露任意路径写入或 shell。"""
        from claude_agent_sdk import tool, create_sdk_mcp_server
        @tool('repair_check', 'Apply exact minimal edits to current candidate and run clangd. Repeat in this session until passed.',
              {'type': 'object', 'properties': {'edits': {'type': 'array', 'items': {
                  'type': 'object', 'properties': {'old': {'type': 'string'}, 'new': {'type': 'string'}},
                  'required': ['old', 'new']}}}, 'required': ['edits']})
        async def repair_check(args):
            """将 MCP 请求交给串行化的候选编辑/检查事务。"""
            return await self.repair_check(args['edits'])
        return create_sdk_mcp_server(name='repair', tools=[repair_check])


class ProbeRepairWorkspace(RepairWorkspace):
    """复用固定候选补丁事务，在一次会话内执行真实构建和 probe。"""

    stop_after_validation = True

    async def repair_probe(self, edits: list) -> dict:
        """成功或明确的环境阻塞后停止修改，避免失去已验证的候选。"""
        return await self.repair_check(edits)

    def sdk_server(self):
        """仅暴露 repair_probe；编辑与真实检查通过一个 MCP 调用串行完成。"""
        from claude_agent_sdk import tool, create_sdk_mcp_server

        @tool('repair_probe', 'Apply exact minimal edits to the current candidate, build/link QEMU and verify the expected guest driver. Repeat on device failures in this session.',
              {'type': 'object', 'properties': {'edits': {'type': 'array', 'items': {
                  'type': 'object', 'properties': {'old': {'type': 'string'}, 'new': {'type': 'string'}},
                  'required': ['old', 'new']}}}, 'required': ['edits']})
        async def repair_probe(args):
            """将模型的小补丁交给宿主候选与真实验证事务。"""
            return await self.repair_probe(args['edits'])

        return create_sdk_mcp_server(name='repair', tools=[repair_probe])


def read_operations(model: dict) -> list:
    """统一读节点判定，供初始轻量索引和按需原始记录查询复用。"""
    return [op for op in model.get('ops', [])
            if op.get('operation', {}).get('rw') == 'R'
            or 'read' in str(op.get('operation', {}).get('accessor', '')).lower()
            or 'read' in str(op.get('operation', {}).get('type', '')).lower()
            or 'read' in str(op.get('callee', {}).get('name', '')).lower()
            or 'mmioread' in json.dumps(op).lower()]

"""模型调用的工具列表"""
class EvidenceStore:
    def __init__(self, model: dict, source_root: Path, max_chars: int = 90000, record_audit: bool = False):
        self.model = model
        self.root = source_root.resolve()
        self.max_chars = max_chars
        self.used_chars = 0
        self.audit: list[dict] = []
        self.record_audit = record_audit
        self.calls = 0
        self.duplicate_calls = 0
        self.omitted_lines = 0
        self.reset_session()
        self.owners: dict[str, str] = {}
        for name, fn in model.get('funcs', {}).items():
            for row in fn.get('paths', []):
                for site in row.get('sites', []):
                    if site in self.owners and self.owners[site] != name:
                        raise ValueError(f'Site {site} belongs to multiple functions')
                    self.owners[site] = name
        # Unresolved indirect sites can be absent from the compact paths graph.
        for call in model.get('unresolved_calls', []):
            site, name = call['site_id'], call.get('function')
            if name:
                if site in self.owners and self.owners[site] != name:
                    raise ValueError(f'Site {site} belongs to multiple functions')
                self.owners[site] = name
        self.sites: dict[str, tuple[str, dict]] = {}
        for section in ('ops', 'unresolved_calls'):
            for record in model.get(section, []):
                site = record['site_id']
                if site in self.sites:
                    raise ValueError(f'Duplicate site {site} in ops/unresolved_calls')
                self.sites[site] = (section, record)

    def reset_session(self):
        """清空会话内去重记录；独立修复会话可重新读取证据，累计预算不重置。"""
        self.seen_queries = {}
        self.seen_lines = {}

    def stats(self) -> dict:
        """返回精简去重指标，不保存查询正文或完整工具日志。"""
        return {'duplicate_calls': self.duplicate_calls, 'omitted_source_lines': self.omitted_lines,
                'returned_chars': self.used_chars, 'char_budget': self.max_chars}

    def read_nodes(self, offset: int = 0, limit: int = 5, key: str = '') -> dict:
        """按需分页返回 read/MMIOREAD 原始节点，复用 analysis 的过滤与分页规则。"""
        from_model = read_operations(self.model)
        # Reuse the same bounded tool transport and character budget.
        return self._page(from_model, key, offset, limit)

    def _page(self, value: list, key: str, offset: int, limit: int) -> dict:
        """统一原始记录的字面过滤和分页，避免复制分页实现。"""
        if offset < 0 or not 1 <= limit <= 20:
            raise ValueError('offset >= 0; limit must be 1..20')
        if key:
            value = [x for x in value if key in json.dumps(x, ensure_ascii=False)]
        return {'total': len(value), 'offset': offset, 'items': value[offset:offset + limit],
                'next_offset': offset + limit if offset + limit < len(value) else None}

    def analysis(self, section: str, key: str = '', offset: int | None = None,
                 limit: int | None = None) -> Any:
        """精确查询返回唯一完整对象；其他顶层字段按字面过滤后分页。"""
        if section in ('function', 'site'):
            if not key:
                raise ValueError('Exact function/site lookup requires a nonempty key')
            if offset is not None or limit is not None:
                raise ValueError('Exact function/site lookup does not accept offset/limit')
        if section == 'function':
            fn = self.model.get('funcs', {}).get(key)
            if fn is None:
                return {'error': 'function not recorded; absence does not prove no effects'}
            return {**fn, 'name': key}
        if section == 'site':
            match = self.sites.get(key)
            if match is None:
                return {'site_id': key, 'error': 'site not recorded in ops or unresolved_calls'}
            record_section, record = match
            return {'name': self.owners.get(key), record_section: record}
        offset = 0 if offset is None else offset
        limit = 5 if limit is None else limit
        if offset < 0 or not 1 <= limit <= 20:
            raise ValueError('offset >= 0; limit must be 1..20')
        if section not in self.model:
            return {'error': 'unknown section', 'sections': list(self.model)}
        value = self.model[section]
        if isinstance(value, dict):
            value = [{'name': k, 'value': v} for k, v in value.items() if not key or key in k]
            key = ''
        elif not isinstance(value, list):
            return value
        return self._page(value, key, offset, limit)

    def resolve(self, source: str) -> tuple[Path, int | None]:
        source = source.split(' | ', 1)[0].strip()
        if source.startswith('IR:') or source == 'source unavailable':
            raise ValueError('No source location; query enclosing function/site instead')
        match = re.match(r'^(.*?)(?::|\s+)(\d+)$', source)
        line = int(match[2]) if match else None
        raw = Path(match[1] if match else source)
        if '..' in raw.parts:
            raise ValueError('Path traversal is not a source reference')
        if raw.is_absolute() and raw.is_relative_to(self.root):
            candidate = raw
        elif raw.is_absolute() or self.root.name in raw.parts:
            parts = raw.parts
            if self.root.name not in parts:
                raise ValueError('Absolute source path outside configured source root')
            candidate = self.root.joinpath(*parts[parts.index(self.root.name) + 1:])
        else:
            candidate = self.root / raw
        candidate = candidate.resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError('Source escapes configured root')
        if not candidate.exists():
            raise FileNotFoundError(f'{candidate}; for basename-only references use scoped search or enclosing function source')
        return candidate, line

    def read_source(self, source: str, start: int = 0, count: int = 40) -> dict:
        if not 1 <= count <= 160 or start < 0:
            raise ValueError('count must be 1..160; start >= 0')
        path, anchor = self.resolve(source)
        if not path.is_file() or path.suffix not in ('.c', '.h', '.inc'):
            raise ValueError('Read only C source/header files')
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        first = start or max(1, (anchor or 1) - 12)
        return {'path': str(path), 'anchor': anchor, 'start': first, 'total_lines': len(lines),
                'text': '\n'.join(f'{i + 1}: {lines[i]}' for i in range(first - 1, min(len(lines), first - 1 + count)))}

    def search_source(self, scope: str, text: str, limit: int = 15) -> dict:
        if not text or '\n' in text or not 1 <= limit <= 200:
            raise ValueError('Provide a nonempty literal on one line; limit 1..200')
        path, _ = self.resolve(scope)
        if path == self.root:
            raise ValueError('Choose a driver subtree, include subtree, or individual file')
        # Stream and terminate after the limit; never buffer a whole-kernel search.
        command = ['rg', '-n', '-F', '--no-heading', '--color', 'never', '--max-columns', '500',
                   '--glob', '*.c', '--glob', '*.h', '--', text, str(path)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            hits = []
            for line in proc.stdout:
                hits.append(line.rstrip())
                if len(hits) > limit:
                    proc.terminate()
                    break
            _, err = proc.communicate(timeout=15)
            if proc.returncode not in (0, 1, -15):
                raise RuntimeError(err[:1000])
        return {'matches': hits[:limit], 'truncated': len(hits) > limit}

    def invoke(self, name: str, args: dict) -> dict:
        """执行有预算的只读查询；成功返回后才登记重复请求和源码行。"""
        try:
            method = getattr(self, name)
            bound = inspect.signature(method).bind(**args)
            bound.apply_defaults()
            query_key = json.dumps([name, bound.arguments], sort_keys=True, ensure_ascii=False)
            duplicate = query_key in self.seen_queries
            pending_lines = {}
            omitted = 0
            if duplicate:
                value = {'already_returned': self.seen_queries[query_key],
                         'note': 'Reuse evidence from this session. Query only a missing range/site.'}
            else:
                value = method(**args)
                if name == 'read_source':
                    known = self.seen_lines.get(value['path'], {})
                    fresh = []
                    for line in value['text'].splitlines():
                        number = int(line.split(':', 1)[0])
                        if known.get(number) == line:
                            omitted += 1
                        else:
                            pending_lines[number] = line
                            fresh.append(line)
                    value['text'] = '\n'.join(fresh)
                    if omitted:
                        value['omitted_previously_returned_lines'] = omitted
                        value['note'] = 'Only new/changed lines shown; reuse previous numbered lines.'
            payload = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            if len(payload) > 12000:
                raise ValueError('Response too large; use smaller limit/count or a narrower key; nothing was returned')
            if self.used_chars + len(payload) > self.max_chars:
                raise ValueError('Evidence character budget exhausted; report remaining uncertainty')
            self.used_chars += len(payload)
            if duplicate:
                self.duplicate_calls += 1
            else:
                self.seen_queries[query_key] = f'{name} call {self.calls + 1}'
                if name == 'read_source':
                    self.seen_lines.setdefault(value['path'], {}).update(pending_lines)
                    self.omitted_lines += omitted
            result = {'content': [{'type': 'text', 'text': payload}]}
        except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            result = {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]}
        self.calls += 1
        if self.record_audit:
            self.audit.append({'tool': name, 'args': args, 'result': result})
        return result

    def modeling_server(self):
        """注册 step2 读节点工具，复用分析预算和去重实现。"""
        from claude_agent_sdk import create_sdk_mcp_server, tool
        definitions = [
            ('read_nodes', 'Page only relevant read operations; key filters records. Do not enumerate all reads.',
             {'offset': int, 'limit': int, 'key': str}, self, 'read_nodes'),
        ]
        registered = []
        for name, description, schema, store, method in definitions:
            def bind(target, method_name):
                """绑定目标 EvidenceStore，避免循环闭包引用最后一个工具。"""
                async def call(args):
                    """经统一 invoke 返回预算受限、去重后的 MCP 响应。"""
                    return target.invoke(method_name, args)
                return call
            registered.append(tool(name, description, schema)(bind(store, method)))
        return create_sdk_mcp_server(name='modeling', tools=registered)

    def sdk_server(self, include_analysis: bool = True):
        """按开关注册证据工具；当前 Step1/Step2/Step3 均关闭 analysis。"""
        from claude_agent_sdk import create_sdk_mcp_server, tool
        analysis_schema = {
            'type': 'object',
            'properties': {
                'section': {'type': 'string', 'description': 'function/site for exact lookup; otherwise a model top-level field such as funcs, ops or unresolved_calls.'},
                'key': {'type': 'string', 'description': 'Exact function name or site_id for function/site; optional literal substring filter for other sections.'},
                'offset': {'type': 'integer', 'minimum': 0, 'description': 'List queries only: skip this many filtered records; default 0.'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20, 'description': 'List queries only: maximum records returned; default 5.'},
            },
            'required': ['section'],
            'additionalProperties': False,
        }
        # Claude Code drops this tool when its schema uses oneOf/not conditions.
        # Keep the wire schema simple; analysis() enforces exact-lookup constraints.
        definitions = [
            ('analysis', 'function + exact key returns one complete function object (name, source, paths/CFG). site + exact site_id returns owner name and exactly one ops OR unresolved_calls object. These exact lookups require key and forbid offset/limit; missing records return an error. Other top-level sections (e.g. funcs, ops) use an optional literal substring key and offset/limit pagination, returning total/items/next_offset. Large exact records are rejected, never silently truncated; use scoped source reading if needed.',
             analysis_schema),
            ('read_source', 'Read Linux source when supplied static facts are missing, unresolved, conflicting or insufficient. Reuse supplied facts directly; no prerequisite tool call is required. Read a bounded C/header excerpt using source anchors or symbols. source accepts path:line, path line or path:line | snippet; start=0 centers near reference. Use a full relative/absolute path.',
             {'type': 'object', 'properties': {'source': {'type': 'string'}, 'start': {'type': 'integer', 'minimum': 0}, 'count': {'type': 'integer', 'minimum': 1, 'maximum': 160}}, 'required': ['source']}),
            ('search_source', 'Search Linux source for gaps in supplied static facts; prefer available paths and symbols. Literal search within one driver or include subtree or file; scope may not be entire kernel root.',
             {'type': 'object', 'properties': {'scope': {'type': 'string'}, 'text': {'type': 'string'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200}}, 'required': ['scope', 'text']}),
        ]
        registered = []
        for name, description, schema in definitions:
            if name == 'analysis' and not include_analysis:
                continue
            def bind(tool_name):
                async def call(args):
                    return self.invoke(tool_name, args)
                return call
            registered.append(tool(name, description, schema)(bind(name)))
        return create_sdk_mcp_server(name='evidence', version='1.0.0', tools=registered)
