"""Step4 orchestration regression tests; no model API, guest or paid session."""
import asyncio
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from claude_agent_sdk import ResultMessage
from new_devgen import agent_start as agent
from new_devgen.evidence import ProbeRepairWorkspace
from new_devgen.run_qemu import run_qemu as runner


CODE = '''#define TYPE_PCIBASE_DEVICE "sample_pci"
typedef struct BARInfo { int size; } BARInfo;
struct PCIBaseState { int state; };
static const MemoryRegionOps pcibase_bar0_ops = {};
static const TypeInfo device_info = {};
/* Preserve this device-specific explanation. */
static int pcibase_reset(void) { return 0; }
static void pcibase_register_types(void) {}
type_init(pcibase_register_types);
'''


def result_for(path, passed=False, stage='probe', category='probe_failed', driver=None):
    """Create hash-specific runner evidence for deterministic session tests."""
    return dict(state='completed' if passed else 'failed', stage='verified' if passed else stage,
                passed=passed, failure_category=None if passed else category,
                code_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                linked_build_verified=stage != 'build', probe_verified=passed,
                expected_driver='sample', final_driver=driver or ('sample' if passed else None),
                error=None if passed else 'current failure', blocked_reason=None,
                diagnostics={} if passed else {'err_msg.txt': {'text': 'probe init timeout'}})


def final_message(report):
    """Return a real SDK terminal message without invoking its transport."""
    return ResultMessage(subtype='success', duration_ms=1, duration_api_ms=1, is_error=False,
                         num_turns=2, session_id='offline', result=json.dumps(report))


class Step4Tests(unittest.IsolatedAsyncioTestCase):
    """Verify host-owned success, one-session retries, failure records and budgets."""

    def setUp(self):
        """Prepare isolated inputs; preceding JSON deliberately contains invalid data."""
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / 'results'
        previous = self.base / 'step3'
        previous.mkdir(parents=True)
        (previous / 'sample_pci.c').write_text(CODE)
        (previous / 'run.json').write_text('must not be read')
        (previous / 'result.json').write_text('must not be read')
        self.workspace = self.root / 'workspace'
        self.workspace.mkdir()
        model_dir = self.root / 'analysis/sample'
        model_dir.mkdir(parents=True)
        (model_dir / 'model.json').write_text(json.dumps({
            'device': 'sample', 'schema_version': agent.SCHEMA, 'probe': ['sample_probe'],
            'io': [], 'id_table': {}, 'funcs': {'sample_probe': {'paths': []}},
            'ops': [], 'unresolved_calls': []}))
        self.args = runner.parser().parse_args(['--code', str(previous / 'sample_pci.c')])
        self.args.driver = 'sample'
        self.args.analysis_dir = model_dir.parent
        self.args.template = agent.TEMPLATE
        self.args.source_root = self.root
        self.args.env_file = self.root / 'missing.env'
        self.args.provider = 'deepseek'
        self.args.model = None
        self.args.max_budget_usd = None
        self.args.step4_checks = 3
        self.args.step4_turns = 10
        self.args.step4_timeout = 30
        self.args.step4_evidence_chars = 1000
        self.env_patch = patch.object(agent, 'agent_env', return_value=({}, 'offline'))
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    async def test_initial_success_never_starts_agent_or_loads_analysis(self):
        """A successful probe copies the entire C even for a prior template variant."""
        self.args.analysis_dir = self.root / 'absent'
        with patch.object(agent, 'check_probe', side_effect=lambda a, p: result_for(p, True)), \
             patch('claude_agent_sdk.query') as query, patch.object(agent, 'build_summary_step4') as summary:
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 0)
        query.assert_not_called()
        summary.assert_not_called()
        out = self.base / 'step4'
        self.assertEqual((out / 'sample_pci.c').read_text(), CODE)
        meta = json.loads((out / 'run.json').read_text())
        self.assertTrue(meta['probe_verified'])
        self.assertFalse(meta['functional_verified'])
        self.assertEqual(meta['agent_calls'], 0)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ['run.json', 'sample_pci.c'])

    async def test_two_repairs_in_one_session(self):
        """Build and probe failures can each be fixed in a single SDK query."""
        calls = []

        async def checker(args, path):
            """Fail twice, then bind the same candidate hash to the expected driver."""
            calls.append(path.read_text())
            return result_for(path, len(calls) == 3, 'build' if len(calls) == 1 else 'probe',
                              'build_failed' if len(calls) == 1 else 'probe_failed')

        async def query(*, prompt, options):
            """Exercise the actual patch transactions inside a fake SDK stream."""
            self.assertIn('STATIC SUMMARY', prompt)
            self.assertIn('PCI TEMPLATE', prompt)
            self.assertNotIn('analysis', ' '.join(options.allowed_tools))
            workspace = options.mcp_servers['repair']
            for old, new in [('return 0;', 'return 1;'), ('return 1;', 'return 2;')]:
                response = await workspace.repair_probe([{'old': old, 'new': new}])
                self.assertNotIn('isError', response)
            yield final_message(dict(status='ok', code_sha256=workspace.validation['code_sha256'],
                                     changes=['Fix initialization'], needed_sources=[], blocked_reason=None))

        with patch.object(agent, 'check_probe', side_effect=checker), \
             patch.object(ProbeRepairWorkspace, 'sdk_server', lambda self: self), \
             patch('claude_agent_sdk.query', side_effect=query) as sdk_query:
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 0)
        self.assertEqual(sdk_query.call_count, 1)
        meta = json.loads((self.base / 'step4/run.json').read_text())
        self.assertEqual(meta['repair_checks'], 2)
        self.assertEqual(len(meta['attempts']), 3)
        self.assertIn('return 2;', (self.base / 'step4/sample_pci.c').read_text())
        self.assertTrue(meta['probe_verified'])

    async def test_false_success_keeps_previous_success_and_failure_evidence(self):
        """An agent claim without a successful check never overwrites a prior result."""
        out = self.base / 'step4'
        out.mkdir()
        (out / 'sample_pci.c').write_text('previous success')
        (out / 'run.json').write_text('previous metadata')

        async def query(**kwargs):
            """Claim success using the input hash despite its failed probe."""
            yield final_message(dict(status='ok', code_sha256=hashlib.sha256(CODE.encode()).hexdigest(),
                                     changes=[], needed_sources=[], blocked_reason=None))

        with patch.object(agent, 'check_probe', side_effect=lambda a, p: result_for(p)), \
             patch('claude_agent_sdk.query', side_effect=query):
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 1)
        self.assertEqual((out / 'sample_pci.c').read_text(), 'previous success')
        self.assertEqual((out / 'run.json').read_text(), 'previous metadata')
        failure = json.loads((out / 'failure.json').read_text())
        self.assertEqual(failure['failure_stage'], 'probe')
        self.assertEqual(failure['attempts'][0]['diagnostics']['err_msg.txt']['text'], 'probe init timeout')
        self.assertFalse(failure['probe_verified'])

    async def test_blocked_reason_and_symbols_are_retained(self):
        """Evidence gaps keep a concrete reason and missing symbols in failure.json."""
        async def query(**kwargs):
            """Report an explicit evidence blocker in the same session."""
            yield final_message(dict(status='blocked', changes=[], needed_sources=['struct:sample_ops'],
                                     blocked_reason='Missing variant callback definition'))

        with patch.object(agent, 'check_probe', side_effect=lambda a, p: result_for(p)), \
             patch('claude_agent_sdk.query', side_effect=query):
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 1)
        failure = json.loads((self.base / 'step4/failure.json').read_text())
        self.assertIn('variant callback', failure['error'])
        self.assertEqual(failure['repair_report']['needed_sources'], ['struct:sample_ops'])

    async def test_configuration_error_never_starts_repair_session(self):
        """A known missing prerequisite is recorded without a paid model call."""
        async def checker(args, path):
            """Report the runner's precise configuration failure."""
            result = result_for(path, stage='preflight', category='configuration_error')
            result['blocked_reason'] = 'Missing --kernel'
            return result

        with patch.object(agent, 'check_probe', side_effect=checker), patch('claude_agent_sdk.query') as query:
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 1)
        query.assert_not_called()

    async def test_patch_atomicity_budget_and_stop_after_success(self):
        """Ambiguous patches leave the candidate intact; checks are bounded and terminal."""
        path = self.workspace / 'sample_pci.c'
        path.write_text(CODE)
        checker = AsyncMock(side_effect=lambda: result_for(path, True))
        repair = ProbeRepairWorkspace(path, checker, lambda c: None, 1)
        invalid = await repair.repair_probe([{'old': 'return 0;', 'new': 'return 1;'},
                                            {'old': 'absent', 'new': 'x'}])
        self.assertTrue(invalid['isError'])
        self.assertEqual(path.read_text(), CODE)
        self.assertEqual(repair.checks, 0)
        await repair.repair_probe([{'old': 'return 0;', 'new': 'return 1;'}])
        terminal = await repair.repair_probe([{'old': 'return 1;', 'new': 'return 2;'}])
        self.assertTrue(terminal['isError'])
        self.assertEqual(checker.await_count, 1)
        self.assertIn('return 1;', path.read_text())
        failed = ProbeRepairWorkspace(path, AsyncMock(return_value=result_for(path)), lambda c: None, 1)
        await failed.repair_probe([])
        exhausted = await failed.repair_probe([])
        self.assertTrue(exhausted['isError'])
        self.assertIn('budget', exhausted['content'][0]['text'])

    async def test_runner_adapter_checks_actual_driver_and_final_hash(self):
        """Exit zero and a binding marker are insufficient for a different driver/hash."""
        path = self.workspace / 'sample_pci.c'
        path.write_text(CODE)
        for wrong in ('driver', 'hash'):
            payload = result_for(path, True, driver='other' if wrong == 'driver' else None)
            if wrong == 'hash':
                payload['code_sha256'] = 'outdated'
            proc = AsyncMock()
            proc.communicate.return_value = (json.dumps(payload).encode(), b'')
            proc.returncode = 0
            with patch('asyncio.create_subprocess_exec', return_value=proc):
                self.assertFalse((await agent.check_probe(self.args, path))['passed'])

    async def test_cancellation_waits_for_runner_cleanup_and_keeps_stage(self):
        """Interrupt the actual child process and await its cleanup before propagating cancellation."""
        path = self.workspace / 'sample_pci.c'
        path.write_text(CODE)
        fake_root = self.root / 'runner'
        (fake_root / 'run_qemu').mkdir(parents=True)
        ready, cleaned = fake_root / 'ready', fake_root / 'cleaned'
        payload = result_for(path, stage='build', category='cancelled')
        script = '\n'.join(['import time, json', 'from pathlib import Path', 'try:',
            f'    Path({str(ready)!r}).touch()', '    time.sleep(30)', 'except KeyboardInterrupt:',
            f'    Path({str(cleaned)!r}).touch()', f'    print({json.dumps(payload)!r})'])
        (fake_root / 'run_qemu/run_qemu.py').write_text(script)
        interrupted = []

        async def checking():
            """Capture cancellation evidence at the direct caller, as execute_step4 does."""
            try:
                return await agent.check_probe(self.args, path)
            except asyncio.CancelledError as exc:
                interrupted.append(exc.validation)
                raise

        with patch.object(agent, 'HERE', fake_root):
            task = asyncio.create_task(checking())
            try:
                for _ in range(200):
                    if ready.exists():
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(ready.exists())
            finally:
                task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertTrue(cleaned.exists())
        self.assertEqual(interrupted[0]['stage'], 'build')

    async def test_turn_limit_records_one_failed_session(self):
        """Turn exhaustion retains diagnostics and the actual query count, without restarting."""
        async def query(**kwargs):
            """End the sole session with the SDK's turn-limit error."""
            message = final_message({})
            message.subtype, message.is_error = 'error_max_turns', True
            yield message

        with patch.object(agent, 'check_probe', side_effect=lambda a, p: result_for(p)), \
             patch('claude_agent_sdk.query', side_effect=query) as sdk_query:
            self.assertEqual(await agent.execute_step4(self.args, self.base, self.workspace), 1)
        failure = json.loads((self.base / 'step4/failure.json').read_text())
        self.assertEqual(sdk_query.call_count, 1)
        self.assertEqual(failure['agent_calls'], 1)
        self.assertIn('error_max_turns', failure['error'])

    def test_blocker_requires_explicit_dependency_evidence(self):
        """A guest command failure may be a device fault, not necessarily missing modules."""
        evidence = {'failure_category': 'ssh_command_failed', 'diagnostics': {
            'probe_commands.txt': {'text': 'modprobe: ERROR: could not insert sample: No such device'}}}
        self.assertIsNone(agent.probe_blocker(evidence))
        evidence['diagnostics']['probe_commands.txt']['text'] = 'modprobe: FATAL: Module sample not found in directory /lib/modules/7.3.1'
        self.assertIn('module is missing', agent.probe_blocker(evidence))

    def test_publication_failure_restores_old_success(self):
        """A failed directory replacement cannot discard the previous verified result."""
        out = self.base / 'step4'
        out.mkdir()
        (out / 'sample_pci.c').write_text('previous C')
        (out / 'run.json').write_text('previous run')
        rename = Path.rename

        def fail_new_publish(source, target):
            """Fail the staged publication while allowing the backup restore to run."""
            if source.name == 'new':
                raise OSError('simulated publication failure')
            return rename(source, target)

        with patch.object(Path, 'rename', autospec=True, side_effect=fail_new_publish):
            with self.assertRaisesRegex(OSError, 'publication failure'):
                agent.publish_step4(out, 'sample', CODE, {'state': 'completed'})
        self.assertEqual((out / 'sample_pci.c').read_text(), 'previous C')
        self.assertEqual((out / 'run.json').read_text(), 'previous run')
        self.assertFalse(any(self.base.glob('.publish-step4-*')))

    def test_transient_run_does_not_publish_and_keeps_diagnostics(self):
        """Use the real runner orchestration with only build and guest execution stubbed."""
        self.args.code = self.base / 'step3/sample_pci.c'
        self.args.qemu_build = self.root
        self.args.transient = True
        self.args.build_only = False

        def fail_build(args, work, meta):
            """Create a representative real-link failure log inside the temporary workdir."""
            meta['stage'] = 'build'
            (work / 'build_fail.txt').write_text('undefined reference to sample_callback')
            raise runner.ProbeError('build_failed', 'link failed')

        with patch.object(runner, 'preflight', return_value={'code_sha256': hashlib.sha256(CODE.encode()).hexdigest()}), \
             patch.object(runner, 'device_source'), patch.object(runner, 'build', side_effect=fail_build), \
             patch.object(runner, 'publish') as publish:
            result = runner.run_probe(self.args)
        publish.assert_not_called()
        self.assertEqual(result['stage'], 'build')
        self.assertIn('undefined reference', result['diagnostics']['build_fail.txt']['text'])
        self.assertFalse(any(self.root.glob('probe-*')))

    def test_runner_interrupt_restores_meson_and_candidate(self):
        """The real source-registration context rolls back an interrupted build."""
        self.args.code = self.base / 'step3/sample_pci.c'
        self.args.qemu_build = self.root
        self.args.qemu_source = self.root / 'qemu'
        self.args.transient = True
        meson = self.args.qemu_source / 'hw/misc/meson.build'
        meson.parent.mkdir(parents=True)
        meson.write_text('# original meson\n')

        def interrupt(args, work, meta):
            """Interrupt after registration, while the candidate belongs to this attempt."""
            self.assertTrue((meson.parent / 'devgen_probe_candidate.c').exists())
            meta['stage'] = 'build'
            raise KeyboardInterrupt()

        with patch.object(runner, 'preflight', return_value={'code_sha256': hashlib.sha256(CODE.encode()).hexdigest()}), \
             patch.object(runner, 'build', side_effect=interrupt):
            result = runner.run_probe(self.args)
        self.assertEqual(result['failure_category'], 'cancelled')
        self.assertEqual(meson.read_text(), '# original meson\n')
        self.assertFalse((meson.parent / 'devgen_probe_candidate.c').exists())


if __name__ == '__main__':
    unittest.main()
