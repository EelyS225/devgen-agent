import json
import tempfile
import unittest
from pathlib import Path

from new_devgen.agent_step1 import TEMPLATE, parse_result, render_result, agent_env
from new_devgen.evidence import EvidenceStore
from new_devgen.truman_loader import load_summary
from new_devgen.prompt_builder import compose, LEGACY

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('/home/eely/Truman_new/truman-work/linux-7.3.1-analysis')


class PromptTests(unittest.TestCase):
    def test_legacy_rules_preserved_and_conflicts_removed(self):
        summary = load_summary(ROOT / 'new_staticAnalyze/amdxdna/model.json')
        system, prompt, manifest, snapshots = compose(summary, TEMPLATE.read_text(), SOURCE)
        self.assertEqual(system, (LEGACY / 'system.txt').read_text().strip())
        for rule in ('ALWAYS select the FIRST entry ONLY', 'No synthesis, merging, or auto-generation',
                     'NEVER alter non-placeholder logic.', 'pure delta update'):
            self.assertIn(rule, prompt)
        for obsolete in ('it does NOT exist.', 'Partial or empty placeholders MUST NOT remain',
                         'reply with exactly:', '`Relevant_Source`', '`PCI_TEMPLATE`', '`DRIVER_PATH`',
                         '"code": "/* Complete QEMU'):
            self.assertNotIn(obsolete, prompt)
        self.assertIn('function-pointer', prompt.lower())
        self.assertIn('replacements', prompt)
        self.assertEqual(len(manifest['sources']), 6)
        self.assertEqual(len(snapshots), 6)
        self.assertNotIn('step1_agent.md', str(manifest))


class AnalysisTests(unittest.TestCase):
    def test_three_real_models_summary_and_site_join(self):
        for driver in ('amdxdna', 'aic94xx', 'rtw88_8822be'):
            path = ROOT / 'new_staticAnalyze' / driver / 'model.json'
            model = json.loads(path.read_text())
            summary = load_summary(path)
            self.assertEqual(summary['id_table'], model['id_table'])
            self.assertEqual(summary['io'], model['io'])
            self.assertLess(len(json.dumps(summary)), path.stat().st_size // 10)
            self.assertEqual(summary['unknown_top_level_fields'], [])
            self.assertNotIn('function_index', summary)
            self.assertNotIn('samples', summary['operation_digest'])
            store = EvidenceStore(model, SOURCE)
            probe = model['probe'][0]
            page = store.analysis('function', probe, limit=1)
            self.assertEqual(page['items'], model['funcs'][probe]['paths'][:1])
            unresolved = model['unresolved_calls'][0]
            joined = store.analysis('site', unresolved['site_id'])
            self.assertIn(unresolved, joined['unresolved_calls'])
            self.assertIn(unresolved['function'], joined['functions'])

    def test_unresolved_offsets_without_sentinel(self):
        summary = load_summary(ROOT / 'new_staticAnalyze/amdxdna/model.json')
        self.assertGreater(summary['operation_digest']['unresolved_offset_count'], 0)

    def test_unknown_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'model.json'
            path.write_text('{"schema_version":"new-schema"}')
            with self.assertRaises(ValueError):
                load_summary(path)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'linux-test'
        (self.root / 'drivers/demo').mkdir(parents=True)
        self.file = self.root / 'drivers/demo/demo.c'
        self.file.write_text('\n'.join(f'int symbol_{i};' for i in range(100)))
        self.store = EvidenceStore({}, self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_reference_forms_and_relocation(self):
        for source in ('drivers/demo/demo.c:20', 'linux-test/drivers/demo/demo.c 20',
                       '/old/build/linux-test/drivers/demo/demo.c:20 | snippet', str(self.file) + ':20'):
            value = self.store.read_source(source, count=30)
            self.assertEqual(value['anchor'], 20)
            self.assertIn('20: int symbol_19;', value['text'])
        with self.assertRaises(ValueError):
            self.store.read_source('IR: %x = phi')

    def test_limits_and_symlink_escape(self):
        with self.assertRaises(ValueError):
            self.store.read_source('../outside.c')
        with self.assertRaises(ValueError):
            self.store.read_source(str(self.file), count=161)
        outside = Path(self.tmp.name) / 'outside.c'
        outside.write_text('secret')
        (self.root / 'escape.c').symlink_to(outside)
        with self.assertRaises(ValueError):
            self.store.read_source('escape.c')
        self.store.max_chars = 5
        answer = self.store.invoke('read_source', {'source': str(self.file)})
        self.assertTrue(answer['isError'])
        self.assertEqual(self.store.used_chars, 0)

    def test_literal_search_scope_and_truncation(self):
        hits = self.store.search_source('drivers/demo', 'symbol_', limit=3)
        self.assertEqual(len(hits['matches']), 3)
        self.assertTrue(hits['truncated'])
        with self.assertRaises(ValueError):
            self.store.search_source('.', 'symbol')


class OutputTests(unittest.TestCase):
    def result(self):
        return {'status': 'partial', 'replacements': [
            {'placeholder': 'VENDOR_ID', 'value': '0x1022', 'evidence': ['model:id_table.第一项最终值[0]']}],
            'facts': [], 'unresolved': [{'item': 'bar', 'reason': 'unknown', 'next_lookup': 'driver.c:2'}], 'next_steps': []}

    def test_template_preserved_and_partial_is_not_probe_success(self):
        template = TEMPLATE.read_text()
        code, validation = render_result(self.result(), template, 'amdxdna')
        self.assertEqual(code, template.replace('#VENDOR_ID#', '0x1022').replace('`DRIVER_NAME`', 'amdxdna'))
        self.assertIn('#MMIO_Read_Func#', code)
        self.assertFalse(validation['compiled'])
        self.assertFalse(validation['probe_verified'])

    def test_reject_runtime_slot_missing_evidence_and_sentinel(self):
        for change in ({'placeholder': 'MMIO_Read_Func'}, {'value': '0xDEADC0DE'}, {'evidence': []}):
            result = self.result()
            result['replacements'][0].update(change)
            with self.assertRaises(ValueError):
                render_result(result, TEMPLATE.read_text(), 'amdxdna')

    def test_no_partial_json_recovery_from_failed_or_chatty_response(self):
        with self.assertRaises(ValueError):
            parse_result('analysis prose ' + json.dumps(self.result()))
        self.assertEqual(parse_result('```json\n' + json.dumps(self.result()) + '\n```'), self.result())
        self.assertEqual(parse_result('Here is the result:\n```json\n' + json.dumps(self.result()) + '\n```'), self.result())
        with self.assertRaises(ValueError):
            parse_result('```json\n{}\n```\n```json\n{}\n```')

    def test_deepseek_configuration_is_local(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.env'
            path.write_text('DEEPSEEK_API_KEY=test-not-a-real-key\n')
            with patch.dict(os.environ, {}, clear=True):
                env, model = agent_env(path, 'deepseek', None)
                self.assertEqual(env['ANTHROPIC_BASE_URL'], 'https://api.deepseek.com/anthropic')
                self.assertEqual(model, 'deepseek-v4-pro')
                self.assertNotIn('ANTHROPIC_API_KEY', os.environ)


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_session_three_files_failure_preserves_success(self):
        from argparse import Namespace
        from unittest.mock import patch
        from claude_agent_sdk import ResultMessage
        from new_devgen.agent_step1 import execute
        args = Namespace(source_root=SOURCE, evidence_chars=1000, env_file=Path('/missing'),
                         provider='anthropic', model='test', max_turns=3, max_budget_usd=None,
                         timeout=10, driver='demo')
        good = OutputTests().result()
        calls = []
        async def success(**kwargs):
            calls.append(kwargs)
            yield ResultMessage(subtype='success', duration_ms=1, duration_api_ms=1,
                                is_error=False, num_turns=1, session_id='test', result=json.dumps(good))
        async def failure(**kwargs):
            yield ResultMessage(subtype='error_max_turns', duration_ms=1, duration_api_ms=1,
                                is_error=True, num_turns=1, session_id='test')
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out = base / 'result'
            with patch('claude_agent_sdk.query', success):
                rc = await execute(args, out, base, {}, 'system', 'prompt', TEMPLATE.read_text(), {})
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual({p.name for p in out.iterdir()}, {'demo_pci.c', 'result.json', 'run.json'})
            previous = {p.name: p.read_bytes() for p in out.iterdir()}
            with patch('claude_agent_sdk.query', failure):
                rc = await execute(args, out, base, {}, 'system', 'prompt', TEMPLATE.read_text(), {})
            self.assertEqual(rc, 1)
            for name, content in previous.items():
                self.assertEqual((out / name).read_bytes(), content)
            self.assertTrue((out / 'failure.json').exists())


if __name__ == '__main__':
    unittest.main()
