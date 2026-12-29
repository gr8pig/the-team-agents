"""Offline usage, concurrency and real runner admission tests; no paid engines."""
import datetime as dt
import json
import multiprocessing
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runners/lib"))
import budget
import policy
import usage


def admit_one(config, ledger, task, queue):
    queue.put(budget.reserve(config, ledger, "beacon", task, "codex")["status"])


class UsageTest(unittest.TestCase):
    def test_claude_final_usage_includes_cache_without_double_counting_model_usage(self):
        raw = {"type": "result", "total_cost_usd": 0.015, "usage": {"input_tokens": 100, "cache_read_input_tokens": 200,
               "cache_creation_input_tokens": 50, "output_tokens": 40}, "modelUsage": {"model-a": {"inputTokens": 9999}}}
        meter, cost = usage.extract("claude", json.dumps(raw))
        self.assertEqual((meter["input_tokens"], meter["total_tokens"], meter["model"]), (350, 390, "model-a"))
        self.assertEqual(cost["amount_usd"], 0.015)
        self.assertFalse(policy.validate(meter, usage.USAGE_SCHEMA))

    def test_codex_sums_turns_and_prices_cached_input_once(self):
        text = '\n'.join(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 100}}) for _ in range(2))
        meter, cost = usage.extract("codex", text, "test", {"test": {"id": "test-card", "input_usd_per_million": 1,
                                      "cached_input_usd_per_million": .1, "output_usd_per_million": 2}})
        self.assertEqual(meter["total_tokens"], 2200)
        self.assertAlmostEqual(cost["amount_usd"], .00096)
        self.assertEqual(cost["status"], "estimated")

    def test_missing_usage_and_unknown_prices_are_unavailable(self):
        meter, cost = usage.extract("codex", '{}')
        self.assertEqual(meter["status"], "unavailable")
        self.assertIsNone(cost["amount_usd"])
        meter, cost = usage.extract("codex", '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}', "unknown")
        self.assertEqual(meter["total_tokens"], 15)
        self.assertIsNone(cost["amount_usd"])

    def test_invalid_counts_costs_and_cache_cannot_create_free_budget(self):
        for bad in (-1, True, "12", float('nan'), float('inf')):
            meter, cost = usage.extract("claude", json.dumps({"type": "result", "total_cost_usd": bad, "usage": {"input_tokens": bad, "output_tokens": 2}}))
            self.assertEqual(meter["status"], "partial")
            self.assertIsNone(cost["amount_usd"])
        meter, cost = usage.extract("codex", '{"type":"turn.completed","usage":{"input_tokens":1,"cached_input_tokens":2,"output_tokens":3}}', 'test', {'test': {}})
        self.assertEqual(meter['status'], 'partial')
        self.assertIsNone(cost['amount_usd'])

    def test_timeout_keeps_completed_tokens_without_claiming_complete_cost(self):
        text = '{"type":"turn.completed","usage":{"input_tokens":100,"output_tokens":10}}\n{"type":"turn.started"}'
        meter, cost = usage.extract("codex", text, complete=False)
        self.assertEqual(meter["input_tokens"], 100)
        self.assertEqual(meter["status"], "partial")
        self.assertIsNone(cost["amount_usd"])

    def test_claude_budget_failure_still_has_reported_cost(self):
        meter, cost = usage.extract("claude", '{"type":"result","subtype":"error_max_budget_usd","total_cost_usd":1.02}', complete=False)
        self.assertEqual(cost["amount_usd"], 1.02)


class BudgetFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = json.loads((ROOT / "policies/budgets.json").read_text())
        self.config_path = self.root / "config.json"
        self.ledger = self.root / "ledger.json"
        self.ledger.write_text('{"version":1,"entries":{}}')
        self.save_config()

    def save_config(self):
        self.config_path.write_text(json.dumps(self.config))

    def reserve(self, task="t_001", **kwargs):
        return budget.reserve(str(self.config_path), str(self.ledger), "beacon", task, "claude", **kwargs)


class BudgetTest(BudgetFixture):
    def test_shared_reservation_prevents_double_admission_across_projects(self):
        self.assertEqual(self.reserve()["status"], "admitted")
        other = budget.reserve(str(self.config_path), str(self.ledger), "harbor", "t_001", "codex")
        self.assertEqual(other["status"], "blocked")

    def test_concurrent_processes_only_admit_one_dollar(self):
        ctx = multiprocessing.get_context("spawn")
        queue = ctx.Queue()
        jobs = [ctx.Process(target=admit_one, args=(str(self.config_path), str(self.ledger), f"t_{i:03}", queue)) for i in range(4)]
        for p in jobs: p.start()
        for p in jobs:
            p.join(10)
            self.assertEqual(p.exitcode, 0)
        results = [queue.get(timeout=2) for _ in jobs]
        self.assertEqual(results.count("admitted"), 1)
        self.assertEqual(results.count("blocked"), 3)

    def test_settlement_returns_unused_capacity_and_is_idempotent(self):
        self.reserve()
        cost = {"status": "reported", "amount_usd": .25}
        budget.update(str(self.ledger), "beacon", "t_001", "settle", cost)
        budget.update(str(self.ledger), "beacon", "t_001", "settle", cost)
        self.assertEqual(self.reserve("t_002")["max_cost_usd"], .75)

    def test_unknown_spend_and_active_jobs_stay_reserved_after_reset(self):
        yesterday = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
        self.reserve(now=yesterday)
        budget.update(str(self.ledger), "beacon", "t_001", "settle")
        self.assertEqual(self.reserve("t_002")["status"], "blocked")
        state = budget.snapshot(self.config, budget.load_ledger(str(self.ledger)))
        self.assertEqual((state['unknown_runs'], state['reserved_usd']), (1, 1))

    def test_cleanup_releases_only_before_engine_start(self):
        self.reserve()
        budget.update(str(self.ledger), 'beacon', 't_001', 'cleanup')
        self.assertEqual(self.reserve('t_002')['status'], 'admitted')
        budget.update(str(self.ledger), 'beacon', 't_002', 'start')
        budget.update(str(self.ledger), 'beacon', 't_002', 'cleanup')
        self.assertEqual(self.reserve('t_003')['status'], 'blocked')

    def test_zero_caps_block_and_task_override_can_only_tighten(self):
        self.assertEqual(self.reserve(task_limit=0)['status'], 'blocked')
        self.assertEqual(self.reserve(task_limit=5)['max_cost_usd'], 1)
        budget.update(str(self.ledger), 'beacon', 't_001', 'cleanup')
        self.assertEqual(self.reserve('t_002', task_limit=.1)['max_cost_usd'], .1)

    def test_per_project_overrides_and_global_ceiling_both_apply(self):
        self.config['projects']['beacon'] = {'daily_usd': .2, 'per_run_usd': .1}
        self.save_config()
        self.assertEqual(self.reserve()['max_cost_usd'], .1)
        self.assertEqual(self.reserve('t_002')['max_cost_usd'], .1)
        self.assertEqual(self.reserve('t_003')['status'], 'blocked')

    def test_dry_run_does_not_write_a_ledger_or_lock(self):
        before = self.ledger.read_text()
        self.reserve(dry_run=True)
        self.assertEqual(self.ledger.read_text(), before)
        self.assertFalse(Path(str(self.ledger)+'.lock').exists())

    def test_reset_uses_local_wall_clock_including_dst(self):
        before = dt.datetime(2026, 10, 13, 0, 59, tzinfo=dt.timezone.utc)
        after = dt.datetime(2026, 10, 13, 1, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(budget.period(self.config, before)[0], '2026-10-12')
        self.assertEqual(budget.period(self.config, after)[0], '2026-10-13')
        # 03:00 on the day clocks go back has UTC+01, not yesterday's UTC+02.
        day, reset = budget.period(self.config, dt.datetime(2026, 10, 24, 12, tzinfo=dt.timezone.utc))
        self.assertEqual(reset, '2026-10-25T03:00:00+01:00')

    def test_corrupt_ledger_and_config_fail_closed(self):
        self.ledger.write_text('not JSON')
        with self.assertRaises(ValueError): self.reserve()
        self.config['daily_usd'] = float('nan')
        with self.assertRaises(ValueError): budget.validate_config(self.config)

    def test_missing_ledger_cannot_reset_the_daily_balance(self):
        self.ledger.unlink()
        with self.assertRaisesRegex(ValueError, 'ledger is missing'): self.reserve()

    def test_overrun_charges_actual_spend_and_blocks_next_job(self):
        self.reserve()
        row = budget.update(str(self.ledger), 'beacon', 't_001', 'settle', {'status':'reported','amount_usd':1.2})
        self.assertTrue(row['exceeded'])
        self.assertEqual(self.reserve('t_002')['status'], 'blocked')

    def test_run_crossing_reset_charges_settlement_day(self):
        self.reserve(now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2))
        budget.update(str(self.ledger), 'beacon', 't_001', 'settle', {'status':'reported','amount_usd':.6})
        state = budget.snapshot(self.config, budget.load_ledger(str(self.ledger)))
        self.assertEqual(state['spent_usd'], .6)
        self.assertEqual(self.reserve('t_002')['max_cost_usd'], .4)

    def test_legacy_and_new_contracts_validate_against_both_schemas(self):
        task = {'task_id':'t_001','project':'beacon','title':'Budget fixture','objective':'Check controls',
                'acceptance':['works'],'test_commands':[],'risk':'low','worker':'claude','production_access':False}
        self.assertFalse(policy.validate(task, policy.TASK_SCHEMA))
        task['budget'] = {'max_cost_usd': .2}
        self.assertFalse(policy.validate(task, policy.load_schema('task', str(ROOT/'schemas'))[0]))
        task['budget']['max_cost_usd'] = float('inf')
        self.assertTrue(policy.validate(task, policy.TASK_SCHEMA))


class RunnerIntegrationTest(BudgetFixture):
    def setUp(self):
        super().setUp()
        self.repo = self.root/'repo'
        self.repo.mkdir()
        self.env = {**os.environ, 'AGENT_BUDGET_CONFIG':str(self.config_path), 'AGENT_BUDGET_LEDGER':str(self.ledger),
                    'AGENT_SCHEMA_DIR':str(ROOT/'schemas'), 'RUNNER_ROOT':str(self.root/'runner'),
                    'AGENT_REPO_DIR':str(self.repo), 'AGENT_ENGINE_FAKE':'1',
                    'GIT_AUTHOR_NAME':'fixture', 'GIT_AUTHOR_EMAIL':'fixture@example.org',
                    'GIT_COMMITTER_NAME':'fixture', 'GIT_COMMITTER_EMAIL':'fixture@example.org'}
        for args in (['init','-q','-b','main'], ['commit','--allow-empty','-qm','fixture']):
            subprocess.run(['git','-C',str(self.repo), *args],env=self.env,check=True,capture_output=True)
        engine = self.root/'fake-engine'
        engine.write_text('#!/bin/bash\nprintf "%s\\n" "$*" > "$RUNNER_ROOT/engine-called"\nif [ "$AGENT_ENGINE" = "claude" ]; then\n echo \'{"type":"result","subtype":"success","total_cost_usd":0.05,"result":"fixture completed","usage":{"input_tokens":10,"output_tokens":5}}\'\nelse\n echo \'{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\'\n if [ "${HANG:-0}" = "1" ]; then sleep 60; fi\nfi\n')
        engine.chmod(0o755)
        self.env['AGENT_FAKE_ENGINE_BIN'] = str(engine)

    def run_job(self, task='t_001', engine='claude', extra=None, env=None, dry=False):
        body = {'task_id':task,'project':'beacon','title':'Budget fixture','objective':'Check admission','acceptance':['works'],
                'test_commands':[],'risk':'low','worker':engine,'production_access':False}
        body.update(extra or {})
        path = self.root/f'{task}.json'; path.write_text(json.dumps(body))
        return subprocess.run(['bash',str(ROOT/'runners/agent-job'),'run','--project','beacon','--engine',engine,
                               '--task-file',str(path),*(['--dry-run'] if dry else [])],env={**self.env,**(env or {})},capture_output=True,text=True,timeout=20)

    def test_native_cap_and_receipts_persist_through_runner_finalization(self):
        result = self.run_job(extra={'budget':{'max_cost_usd':.2}})
        self.assertEqual(result.returncode,0,result.stderr)
        run = self.root/'runner/runs/t_001'
        receipt = json.loads((run/'result.json').read_text())
        self.assertEqual(receipt['usage']['total_tokens'],15)
        self.assertEqual(receipt['cost']['amount_usd'],.05)
        self.assertEqual(receipt['budget']['status'],'settled')
        self.assertIn('--max-budget-usd 0.2',(self.root/'runner/engine-called').read_text())
        self.assertFalse(policy.validate(receipt, policy.load_schema('result',str(ROOT/'schemas'))[0]))

    def test_denied_run_never_creates_worktree_or_calls_engine(self):
        self.config['daily_usd'] = 0; self.save_config()
        result = self.run_job()
        self.assertEqual(result.returncode,3,result.stderr)
        self.assertFalse((self.root/'runner/worktrees/t_001').exists())
        self.assertFalse((self.root/'runner/engine-called').exists())
        self.assertEqual(json.loads((self.root/'runner/runs/t_001/state.json').read_text())['state'],'budget_blocked')

    def test_timeout_retains_partial_tokens_and_full_reservation(self):
        result = self.run_job(engine='codex',env={'HANG':'1','AGENT_TIMEOUT_SECONDS':'1'})
        self.assertEqual(result.returncode,124,result.stderr)
        receipt = json.loads((self.root/'runner/runs/t_001/result.json').read_text())
        self.assertEqual(receipt['usage']['status'],'partial')
        self.assertEqual(receipt['usage']['total_tokens'],15)
        self.assertIsNone(receipt['cost']['amount_usd'])
        self.assertEqual(receipt['budget']['status'],'unknown')
        self.assertTrue(receipt['needs_human'])

    def test_admission_dry_run_has_no_durable_side_effects(self):
        before = self.ledger.read_text()
        result = self.run_job(dry=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['budget']['max_cost_usd'],1)
        self.assertFalse((self.root/'runner').exists())
        self.assertEqual(self.ledger.read_text(), before)

    def test_operator_reconciliation_updates_ledger_and_run_receipts(self):
        result = self.run_job(engine='codex')
        self.assertEqual(result.returncode,0,result.stderr)
        path = self.root/'runner/runs/t_001/result.json'
        command = ['python3',str(ROOT/'runners/lib/budget.py'),'settle','--ledger',str(self.ledger),
                   '--project','beacon','--task','t_001','--result',str(path),'--amount-usd','.03']
        settled = subprocess.run(command,capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(settled.stdout)['reconciled_by'],'operator')
        receipt = json.loads(path.read_text())
        self.assertEqual(receipt['cost']['amount_usd'],.03)
        self.assertEqual(receipt['budget']['status'],'settled')
        self.assertFalse(policy.validate(receipt, policy.load_schema('result',str(ROOT/'schemas'))[0]))
        self.assertEqual(budget.snapshot(self.config,budget.load_ledger(str(self.ledger)))['remaining_usd'],.97)

    def test_queue_waits_on_budget_refusal_then_retries_without_marking_failure(self):
        queue = self.root/'queue-runner/queue'
        (queue/'pending').mkdir(parents=True)
        (queue/'pending/t_001.json').write_text(json.dumps({'task_id':'t_001','project':'beacon',
            'title':'Budget queue fixture','objective':'Check retry admission','acceptance':['works'],
            'test_commands':[],'risk':'low','worker':'codex','production_access':False}))
        worker = self.root/'fake-job'
        worker.write_text('#!/bin/bash\nif [ -f "$RUNNER_ROOT/allow" ]; then exit 0; else exit 3; fi\n')
        worker.chmod(0o755)
        process = subprocess.Popen(['bash',str(ROOT/'runners/queue-worker.sh'),'beacon'],
                                   env={**self.env,'RUNNER_ROOT':str(queue.parent),'AGENT_JOB_BIN':str(worker),
                                        'QUEUE_POLL_SECONDS':'1','QUEUE_BUDGET_RETRY_SECONDS':'1'},
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                   start_new_session=True)
        try:
            deadline = time.monotonic()+5
            while not (queue/'blocked/t_001.json').exists() and time.monotonic()<deadline: time.sleep(.05)
            self.assertTrue((queue/'blocked/t_001.json').exists())
            self.assertFalse((queue/'failed/t_001.json').exists())
            (queue.parent/'allow').touch()
            deadline = time.monotonic()+5
            while not (queue/'done/t_001.json').exists() and time.monotonic()<deadline: time.sleep(.05)
            self.assertTrue((queue/'done/t_001.json').exists())
        finally:
            # The whole group: a surviving child could still write while the temp dir is removed.
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
