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

#返回的system为系统提示词，定义 Agent 的身份、总体行为规则  prompt是用户提示词定义本次具体建模任务和约束
def compose(summary: dict, template: str, source_root: Path) -> tuple[str, str, dict, dict]:
    """Return system/user prompts, provenance, and exact source snapshots."""
    #snapshots记录提示词组装来源
    snapshots = {}
    sources = []

    def read(path: Path) -> str:
        raw = path.read_bytes()
        value = raw.decode('utf-8').replace('\r\n', '\n')
        snapshots[f'{path.parent.name}/{path.name}'] = value
        sources.append({'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest()})
        return value

    system = read(LEGACY / 'system.txt').strip()
    global_rules = before(read(LEGACY / 'step0.txt'), '### Output Format (STRICT)')
    # Under partial static analysis, absent evidence must never imply absent hardware.
    global_rules = replace_once(global_rules,
        'If the driver does NOT reference a feature (DMA / IRQ / MSI / MSI-X / Power / GPIO),\nyou MUST delete the entire corresponding placeholder block.',
        'For this partial-analysis step1, absence of evidence is not proof of absence.\nRecord feature presence/absence with evidence; defer runtime placeholder deletion to Phase 2.')
    global_rules = replace_once(global_rules,
        'If a feature is not referenced by the driver:\n- Delete the entire corresponding placeholder block\n- Do NOT leave empty or stub logic',
        'Only confirmed absence can justify feature removal. In this step1 keep runtime placeholders\nfor Phase 2, and record confirmed absence or uncertainty in facts/unresolved.')
    structure = before(read(LEGACY / 'step1.txt'), '## MISSING INFORMATION HANDLING')
    structure = replace_once(structure, '- Read the driver source code',
        '- First analyze the supplied source-derived Truman evidence; read driver source through tools when facts are missing, unresolved, ambiguous, or conflicting')
    structure = replace_once(structure,
        'If a fact is not **explicitly stated in the driver source**, it does NOT exist.',
        'If a fact is not established by source-derived analysis or source evidence, it is UNKNOWN; do not invent it or infer absence.')
    structure = replace_once(structure,
        'If the driver does NOT reference a feature (DMA / MSI / MSI-X / GPIO / PM / timers):\n- DELETE the entire corresponding placeholder block\n- Partial or empty placeholders MUST NOT remain',
        'With partial analysis, missing references do not prove absence.\nKeep unknown static placeholders and all runtime placeholders for Phase 2.\nAn optional static insertion may be empty only with an explicit justification.')
    structure = structure.replace('`DRIVER_PATH`', f"{source_root} (target: {summary['device']})")
    # Preserve the legacy delta-only discipline without duplicating the whole iteration prompt.
    iteration_raw = read(LEGACY / 'step1_iteration.txt')
    iteration = before(iteration_raw, '## ALLOWED UPDATES (STRUCTURE-ONLY)')
    iteration = iteration.replace('`DRIVER_PATH`', str(source_root))
    adapter = read(HERE / 'prompts/agent_adapter.md')
    guide = read(HERE / 'prompts/truman_format.md')
    excerpt = template[:template.index('/* Forward declarations')]
    excerpt += '\n' + '\n'.join(line for line in template.splitlines()
        if any(f'#{slot}#' in line for slot in ('VENDOR_ID', 'DEVICE_ID', 'CLASS_ID')))
    prompt = '\n\n'.join([
        '# Legacy global modeling rules (step0.txt; output handshake adapted)', global_rules,
        '# Legacy structure phase rules (step1.txt; input/absence handling adapted)', structure,
        '# Source lookup refinement discipline (step1_iteration.txt)',
        'Apply the following delta-only discipline after each tool result within this same agent session. It does not indicate a previous completed run.', iteration,
        '# Agent / static-analysis interface adaptation', adapter,
        '# Static-analysis field semantics', guide,
        'INPUT SUMMARY\n' + json.dumps(summary, ensure_ascii=False, separators=(',', ':')),
        'STATIC TEMPLATE EXCERPT\n' + excerpt.replace('`DRIVER_NAME`', summary['device']),
        'SOURCE ROOT: ' + str(source_root),
    ])
    manifest = {
        'version': 'legacy-step1-agent-v2', 'sources': sources,
        'system_source': str(LEGACY / 'system.txt'),
        'adaptations': [
            'step0: preserve phase/global rules; replace absence-based deletion; omit old output/continue/OK handshake.',
            'step1: preserve static categories, literal-register restriction, BAR evidence rules and hard constraints; replace bulk source input and unknown=absent; defer runtime deletion.',
            'step1_iteration: reuse introduction and delta-only scope after tool results; omit duplicate categories and old output/input scaffolding.',
            'Transport: replacements/facts/unresolved replaces full code/needed_sources; host renders C; unknowns remain explicit.',
            'No two_examples.txt: unrelated full device behavior is unnecessary for static extraction and costs tokens.',
            'Template: send static excerpt only; host preserves full input template; runtime slots are not writable in step1.',
        ],
        'system_sha256': hashlib.sha256(system.encode()).hexdigest(),
        'user_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
        'system_chars': len(system), 'user_chars': len(prompt),
    }
    return system, prompt, manifest, snapshots
