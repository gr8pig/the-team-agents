"""Offline API accounting/controls tests, including runner credential boundaries."""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlsplit, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collectors
from team_api import App


class UsageBudgetAPITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.budget_dir = self.root/'budgets'
        self.budget_dir.mkdir()
        self.cfg = collectors.Config(root=str(self.root), runner_root=str(self.root/'runners'),
                                     budget_config=str(self.budget_dir/'config.json'), budget_ledger=str(self.budget_dir/'ledger.json'))
        self.config = {'enabled':True,'currency':'USD','timezone':'Europe/Berlin','reset_hour':3,
                       'daily_usd':1,'per_run_usd':1,'project_daily_usd':1,'projects':{}}
        Path(self.cfg.budget_config).write_text(json.dumps(self.config))
        Path(self.cfg.budget_ledger).write_text('{"version":1,"entries":{}}')
        self.app = App(self.cfg)

    def call(self, method, path, body=None, transport='unix'):
        url = urlsplit(path)
        return self.app.dispatch(method,url.path,{k:v[-1] for k,v in parse_qs(url.query).items()},body,transport)

    def test_balances_share_runner_reservations_and_owner_limits(self):
        collectors.runner_budget.reserve(self.cfg.budget_config,self.cfg.budget_ledger,'beacon','t_001','codex')
        status, payload = self.call('GET','/budgets?project=beacon')
        self.assertEqual(status,200)
        self.assertEqual(payload['global']['remaining_usd'],0)
        self.assertEqual(payload['projects'][0]['reserved_usd'],1)

    def test_runner_transport_cannot_raise_limits(self):
        _, before = self.call('GET','/budgets')
        change = {**self.config,'daily_usd':100}
        status, payload = self.call('POST','/budgets',change,'tcp')
        self.assertEqual(status,403)
        self.assertEqual(json.loads(Path(self.cfg.budget_config).read_text())['daily_usd'],1)

    def test_owner_save_is_audited_and_zero_stops_admission(self):
        status, payload = self.call('POST','/budgets',{**self.config,'daily_usd':0})
        self.assertEqual(status,200,payload)
        entry = json.loads((self.budget_dir/'changes.jsonl').read_text())
        self.assertEqual(entry['before']['daily_usd'],1)
        self.assertEqual(entry['after']['daily_usd'],0)
        result = collectors.runner_budget.reserve(self.cfg.budget_config,self.cfg.budget_ledger,'beacon','t_001','claude')
        self.assertEqual(result['status'],'blocked')

    def test_invalid_settings_do_not_mutate_policy(self):
        for change in ({'daily_usd':-1}, {'per_run_usd':float('nan')}, {'enabled':1}, {'extra':True}, {'projects':{'../escape':{'daily_usd':1}}}):
            status, _ = self.call('POST','/budgets',{**self.config,**change})
            self.assertEqual(status,400)
        self.assertEqual(json.loads(Path(self.cfg.budget_config).read_text()),self.config)

    def test_failed_sources_are_degraded_without_free_balance(self):
        Path(self.cfg.budget_ledger).write_text('broken')
        _, data = self.call('GET','/budgets')
        self.assertFalse(data['ok'])
        self.assertTrue(data['degraded'])
        self.assertNotIn('global',data)

    def add_run(self, task, cost=None, meter=None):
        path = Path(self.cfg.runner_root)/'beacon/runs'/task
        path.mkdir(parents=True)
        (path/'state.json').write_text(json.dumps({'task_id':task,'state':'done','started_at':dt.datetime.now(dt.timezone.utc).isoformat()}))
        (path/'result.json').write_text(json.dumps({'task_id':task,'status':'success','cost':cost,'usage':meter}))

    def test_usage_summary_keeps_unpriced_runs_distinct_from_zero(self):
        cost = {'status':'reported','currency':'USD','amount_usd':.05,'rate_card':None}
        meter = {'status':'reported','source':'claude.result','model':None,'input_tokens':100,'output_tokens':10,
                 'cached_input_tokens':50,'cache_creation_input_tokens':0,'total_tokens':110}
        self.add_run('t_001',cost,meter)
        self.add_run('t_002')
        _, payload = self.call('GET','/usage?project=beacon')
        self.assertEqual(payload['runs'],2)
        self.assertEqual(payload['known_cost_usd'],.05)
        self.assertEqual(payload['unpriced_runs'],1)
        self.assertEqual(payload['input_tokens'],100)
        self.assertEqual(payload['legacy_runs'],1)

    def test_malformed_or_secret_shaped_meter_is_never_exposed(self):
        self.add_run('t_001',{'status':'reported','amount_usd':-1,'currency':'USD','rate_card':None})
        _, payload = self.call('GET','/work?project=beacon')
        self.assertIsNone(payload['items'][0]['cost'])
        meter = {'status':'reported','source':'Bearer abcdefghijklmnop','model':None,'input_tokens':1,'output_tokens':1,
                 'cached_input_tokens':0,'cache_creation_input_tokens':0,'total_tokens':2}
        self.add_run('t_002',meter=meter)
        _, payload = self.call('GET','/work?project=beacon')
        self.assertNotIn('abcdefghijklmnop',json.dumps(payload))

    def test_budget_block_reason_is_visible_in_work_detail_and_queue(self):
        path = Path(self.cfg.runner_root)/'beacon/runs/t_001'; path.mkdir(parents=True)
        (path/'state.json').write_text('{"state":"budget_blocked","task_id":"t_001"}')
        (path/'budget.json').write_text('{"status":"blocked","reason":"daily budget exhausted","max_cost_usd":0}')
        data = collectors.run_detail(self.cfg,'beacon','t_001')
        self.assertEqual(data['budget']['data']['reason'],'daily budget exhausted')
        queue = Path(self.cfg.runner_root)/'beacon/queue/blocked'; queue.mkdir(parents=True)
        (queue/'t_001.json').write_text('{"task_id":"t_001"}')
        self.assertEqual(collectors._queue_snapshot(queue.parent)['blocked'],1)

    def test_task_cap_survives_structured_brief_and_contract(self):
        body = {'title':'Task','objective':'Scope','acceptance':['works'],'risk':'low','worker':'codex','budget':{'max_cost_usd':.2}}
        self.assertEqual(collectors.compose_brief(body)['budget']['max_cost_usd'],.2)
        self.assertEqual(collectors.compose_task_contract(body,'t_001')['budget']['max_cost_usd'],.2)


if __name__ == '__main__':
    unittest.main()
