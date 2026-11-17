"""Bounded, read-only tools shared by the SDK agent and offline tests."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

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
        self.owners: dict[str, list[str]] = {}
        for name, fn in model.get('funcs', {}).items():
            for row in fn.get('paths', []):
                for site in row.get('sites', []):
                    self.owners.setdefault(site, []).append(name)
        # Unresolved indirect sites can be absent from the compact paths graph.
        for call in model.get('unresolved_calls', []):
            owners = self.owners.setdefault(call['site_id'], [])
            if call.get('function') and call['function'] not in owners:
                owners.append(call['function'])

    def analysis(self, section: str, key: str = '', offset: int = 0, limit: int = 10) -> Any:
        """Page unmodified records; function query includes CFG and associated sites."""
        if offset < 0 or not 1 <= limit <= 20:
            raise ValueError('offset >= 0; limit must be 1..20')
        if section == 'function':
            fn = self.model.get('funcs', {}).get(key)
            if fn is None:
                return {'error': 'function not recorded; absence does not prove no effects'}
            rows = fn.get('paths', [])
            return {'function': key, 'source': fn.get('source'), 'total': len(rows),
                    'offset': offset, 'items': rows[offset:offset + limit],
                    'next_offset': offset + limit if offset + limit < len(rows) else None}
        if section == 'site':
            return {'site_id': key, 'functions': self.owners.get(key, []),
                    'ops': [x for x in self.model.get('ops', []) if x.get('site_id') == key],
                    'unresolved_calls': [x for x in self.model.get('unresolved_calls', []) if x.get('site_id') == key]}
        if section not in self.model:
            return {'error': 'unknown section', 'sections': list(self.model)}
        value = self.model[section]
        if isinstance(value, dict):
            value = [{'name': k, 'value': v} for k, v in value.items() if not key or key in k]
        elif isinstance(value, list):
            if key:
                value = [x for x in value if key in json.dumps(x, ensure_ascii=False)]
        else:
            return value
        return {'total': len(value), 'offset': offset, 'items': value[offset:offset + limit],
                'next_offset': offset + limit if offset + limit < len(value) else None}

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

    def read_source(self, source: str, start: int = 0, count: int = 70) -> dict:
        if not 1 <= count <= 160 or start < 0:
            raise ValueError('count must be 1..160; start >= 0')
        path, anchor = self.resolve(source)
        if not path.is_file() or path.suffix not in ('.c', '.h', '.inc'):
            raise ValueError('Read only C source/header files')
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        first = start or max(1, (anchor or 1) - 12)
        return {'path': str(path), 'anchor': anchor, 'start': first, 'total_lines': len(lines),
                'text': '\n'.join(f'{i + 1}: {lines[i]}' for i in range(first - 1, min(len(lines), first - 1 + count)))}

    def search_source(self, scope: str, text: str, limit: int = 30) -> dict:
        if not text or '\n' in text or not 1 <= limit <= 60:
            raise ValueError('Provide a nonempty literal on one line; limit 1..60')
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
        try:
            value = getattr(self, name)(**args)
            payload = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            if len(payload) > 18000:
                raise ValueError('Response too large; use smaller limit/count or a narrower key; nothing was returned')
            if self.used_chars + len(payload) > self.max_chars:
                raise ValueError('Evidence character budget exhausted; report remaining uncertainty')
            self.used_chars += len(payload)
            result = {'content': [{'type': 'text', 'text': payload}]}
        except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            result = {'isError': True, 'content': [{'type': 'text', 'text': str(exc)}]}
        self.calls += 1
        if self.record_audit:
            self.audit.append({'tool': name, 'args': args, 'result': result})
        return result

    def sdk_server(self):
        from claude_agent_sdk import create_sdk_mcp_server, tool
        definitions = [
            ('analysis', 'Read exact model records. section=function(key=name) pages CFG; site(key=site_id) joins ops/unresolved/owner. Other section names page raw top-level fields; key is literal filter.',
             {'type': 'object', 'properties': {'section': {'type': 'string'}, 'key': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}}, 'required': ['section']}),
            ('read_source', 'Read a bounded C/header excerpt. source accepts path:line, path line or path:line | snippet; start=0 centers near reference. Use a full relative/absolute path.',
             {'type': 'object', 'properties': {'source': {'type': 'string'}, 'start': {'type': 'integer', 'minimum': 0}, 'count': {'type': 'integer', 'minimum': 1, 'maximum': 160}}, 'required': ['source']}),
            ('search_source', 'Literal search within one driver or include subtree or file. Resolve macros/callback initializers; scope may not be entire kernel root.',
             {'type': 'object', 'properties': {'scope': {'type': 'string'}, 'text': {'type': 'string'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 60}}, 'required': ['scope', 'text']}),
        ]
        registered = []
        for name, description, schema in definitions:
            def bind(tool_name):
                async def call(args):
                    return self.invoke(tool_name, args)
                return call
            registered.append(tool(name, description, schema)(bind(name)))
        return create_sdk_mcp_server(name='evidence', version='1.0.0', tools=registered)
