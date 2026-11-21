"""Compose legacy modeling rules with explicit agent/Truman adaptations."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEGACY = HERE.parent / 'DevGen_Core/prompts'


def before(text: str, marker: str) -> str:
    if text.count(marker) != 1:
        raise ValueError(f'Legacy prompt layout changed: expected one {marker!r}')
    return text.split(marker, 1)[0].rstrip('-\n ')


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f'Legacy prompt changed: expected one occurrence of {old!r}')
    return text.replace(old, new, 1)


def template_context(device: str, template: str | None = None) -> str:
    """发送完整 PCI 模板供各阶段参考，已生成设备值仍以当前代码及事实为准。"""
    value = template if template is not None else (HERE / 'prompts/pci_template.txt').read_text()
    return 'PCI TEMPLATE\n```c\n' + value.replace('`DRIVER_NAME`', device) + '\n```'


def compose_step2(code: str, source_root: Path,
                  summary: dict, evidence_chars: int = 120000,
                  template: str | None = None) -> tuple[str, str]:
    """组合旧建模目标、完整 Step2 摘要和按需 Linux 源码补缺协议。"""
    rules = before((LEGACY / 'step2.txt').read_text(), '## STRICT PROHIBITIONS')
    rules = rules.replace('`DRIVER_PATH`', str(source_root))
    rules = replace_once(rules, 'This is the ONLY phase where runtime behavior is implemented.',
                         'This phase implements initial runtime behavior; Step4 makes targeted repairs from actual failures.')
    # The legacy scaffold has known API/configuration defects; preserve evidence,
    # not an invalid msix_uninit call or a revision that prevents PCI matching.
    adapter = (HERE / 'prompts/step2_agent.md').read_text().replace('`DRIVER_PATH`', str(source_root))
    examples = before((LEGACY / 'two_examples.txt').read_text(), '# If you understand my requirements')
    prompt = '\n\n'.join([rules, (HERE / 'prompts/template_rules.md').read_text(), adapter,
        '## QEMU implementation examples\n' + examples,
        '# INPUTS',
        template_context(summary['device'], template),
        '## Static-analysis format\n' + (HERE / 'prompts/static_summary/step2.md').read_text(),
        '## Static-analysis summary\n' + json.dumps(summary, ensure_ascii=False, separators=(',', ':')),
        'STEP1 CODE\n' + code,
        f'Linux source tool-response budget: {evidence_chars} characters; '
        'the supplied summary and output code are outside this budget.'])
    return (LEGACY / 'system.txt').read_text(), prompt


def compose_step4(summary: dict, code: str, failure_records: dict,
                  source_root: Path, template: str | None = None,
                  examples: str = '') -> tuple[str, str]:
    """预备 Step4 提示词：模板、上一版 C、失败记录与摘要；尚未接入运行。"""
    rules = (HERE / 'prompts/step4_agent.md').read_text().replace('`DRIVER_PATH`', str(source_root))
    parts = [rules, (HERE / 'prompts/template_rules.md').read_text(),
        template_context(summary['device'], template),
        'FIELD GUIDE\n' + (HERE / 'prompts/static_summary/step4.md').read_text(),
        'STATIC SUMMARY\n' + json.dumps(summary, ensure_ascii=False, separators=(',', ':')),
        'PREVIOUS CODE\n' + code,
        'RELATED FAILURE RECORDS\n' + json.dumps(failure_records, ensure_ascii=False, separators=(',', ':'))]
    if examples:
        parts.append('OPTIONAL REPAIR EXAMPLES\n' + examples)
    return (LEGACY / 'system.txt').read_text(), '\n\n'.join(parts)


def compose_step3(code: str, validation: dict,
                  source_root: Path, device: str, failure_records: dict | None = None,
                  template: str | None = None) -> tuple[str, str]:
    """组合仅依赖上一版 C、clangd 诊断和失败记录的 Step3 修复提示。"""
    rules = before((LEGACY / 'step3.txt').read_text(), '## MISSING DRIVER SYMBOLS RULE')
    rules = rules.replace('`DRIVER_PATH`', str(source_root))
    adapter = """
## AGENT REPAIR PROTOCOL
Use INITIAL CLANGD CHECK and RELATED FAILURE RECORDS with PREVIOUS CODE.
Historical failures may refer to different code; the current check is authoritative.
Retrieve missing driver symbols only for diagnostic-related gaps before declaring
them unavailable. Do not invent missing definitions or remove required behavior.
PREVIOUS CODE is the initial candidate. Call repair_check with edits=[{old,new}]
using small replacements, not the whole file. Each old must match exactly once in
the current candidate; edits apply sequentially and atomically. The tool runs clangd
and returns diagnostics and code_sha256. On failure, continue fixing/checking in
this same session until passed=true or budget exhaustion. After passed=true,
stop editing/checking and return JSON only:
{"status":"ok", "code_sha256":"hash returned by successful check", "repairs":[], "needed_sources":[]}
If blocked by missing evidence or budget, return status=blocked with a concrete
blocked_reason and needed_sources;
never claim an unchecked success or return full C. Checking covers syntax/API only;
linking and guest/probe execution are unavailable.
"""
    retrieval = (HERE / 'prompts/evidence_retrieval.md').read_text()
    prompt = '\n\n'.join([rules, (HERE / 'prompts/template_rules.md').read_text(), retrieval, adapter,
        template_context(device, template),
        'PREVIOUS CODE\n' + code,
        'RELATED FAILURE RECORDS\n' + json.dumps(failure_records or {}, ensure_ascii=False, separators=(',', ':')),
        'INITIAL CLANGD CHECK\n' + json.dumps(validation, ensure_ascii=False)])
    return (LEGACY / 'system.txt').read_text(), prompt

#返回的system为系统提示词，定义 Agent 的身份、总体行为规则  prompt是用户提示词定义本次具体建模任务和约束
def compose(summary: dict, template: str, source_root: Path) -> tuple[str, str, dict, dict]:
    """Return system/user prompts, provenance, and exact source snapshots."""
    #snapshots记录提示词组装来源
    snapshots = {}
    sources = []

    def read(path: Path) -> str:
        """Read a prompt source and track its provenance without saving copies."""
        raw = path.read_bytes()
        value = raw.decode('utf-8').replace('\r\n', '\n')
        snapshots[f'{path.parent.name}/{path.name}'] = value
        sources.append({'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest()})
        return value

    system = read(LEGACY / 'system.txt').strip()
    # Reuse only the PCI rules and ID/BAR extraction rules from the legacy phases.
    global_rules = read(LEGACY / 'step0.txt').split('### PCI Rules', 1)[1]
    global_rules = '## PCI RULES\n' + before(global_rules, '### QEMU API Constraints')
    structure = read(LEGACY / 'step1.txt').split('### 1. PCI Identification', 1)[1]
    structure = '### 1. PCI Identification' + before(structure, '### 3. Register Offsets')
    # The requested offset-based sizing supersedes the legacy explicit-size-only rule.
    # Keep the legacy file intact and omit only this conflicting paragraph in step1.
    structure = before(structure, '**Only allowed if explicitly defined via**:')
    structure += '\nDo NOT guess or approximate unresolved BAR metadata.'
    adapter = read(HERE / 'prompts/agent_adapter.md')
    guide = read(HERE / 'prompts/static_summary/step1.md')
    template_rules = read(HERE / 'prompts/template_rules.md')
    prompt = '\n\n'.join([
        adapter, template_rules, global_rules, structure,
        '# INPUTS',
        '## Static-analysis format\n' + guide,
        '## Static-analysis summary\n```json\n'
        + json.dumps(summary, ensure_ascii=False, separators=(',', ':')) + '\n```',
        template_context(summary['device'], template),
        '## Linux driver source root\n' + str(source_root),
    ])
    manifest = {
        'version': 'step1-full-template-v11', 'sources': sources,
        'system_source': str(LEGACY / 'system.txt'),
        'adaptations': [
            'step0: retain first PCI entry and fixed device-type rules.',
            'step1: retain PCI identification and BAR evidence rules; scope is ID/BAR metadata only.',
            'BAR size: replace explicit-size-only restriction with power-of-two coverage of maximum offset plus access width; legacy source unchanged.',
            'Retrieval: use supplied id_table/io facts directly; fill missing/insufficient ID/BAR information from source anchors, without an analysis tool in step1.',
            'Completion: require Vendor/Device ID and confirmed BAR metadata; optional static slots do not block step1.',
            'Transport: keep replacements/facts/unresolved JSON; host renders confirmed BAR facts before the registration loop and preserves later-stage placeholders.',
            'Template: send the complete PCI template; Step1 only returns identity/BAR replacements and facts.',
        ],
        'system_sha256': hashlib.sha256(system.encode()).hexdigest(),
        'user_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
        'system_chars': len(system), 'user_chars': len(prompt),
    }
    return system, prompt, manifest, snapshots
