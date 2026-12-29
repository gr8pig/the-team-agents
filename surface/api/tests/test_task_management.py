"""Board controls against a real native-shaped SQLite DB; no live agent work."""
from contextlib import closing
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collectors
from team_api import App
from task_control import apply_action, Refused


class TaskManagementTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for profile in ('beacon', 'research'):
            (self.root / 'profiles' / profile).mkdir(parents=True)
        self.path = self.root / 'boards' / 'beacon' / 'kanban.db'
        self.path.parent.mkdir(parents=True)
        self.brief = {'title': 'Check sources', 'project': 'beacon', 'objective': 'Verify current sources',
                      'acceptance': ['Sources are recorded'], 'risk': 'low', 'worker': 'hermes', 'test_commands': []}
        self.body = collectors.embed_brief('Source context', self.brief)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript('''
                CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,body TEXT,status TEXT,assignee TEXT,
                  priority INTEGER,project_id TEXT,created_by TEXT,claim_lock TEXT,max_runtime_seconds INTEGER,max_retries INTEGER,result TEXT);
                CREATE TABLE task_events(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,kind TEXT,payload TEXT,created_at INTEGER);
                CREATE TABLE task_runs(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,profile TEXT,status TEXT,outcome TEXT,summary TEXT,error TEXT,started_at INTEGER,ended_at INTEGER,last_heartbeat_at INTEGER);
                CREATE TABLE task_links(parent_id TEXT,child_id TEXT);
            ''')
            conn.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', ('t_draft','Check sources',self.body,'blocked','beacon',1,'beacon','team-surface',None,None,None,None))
            conn.execute('INSERT INTO task_events(task_id,kind,payload,created_at) VALUES(?,?,?,?)', ('t_draft','blocked','{"reason":"initial_status"}',1791896400))
        self.cfg = collectors.Config(root=str(self.root),kanban_dir=str(self.root/'boards'),profiles_dir=str(self.root/'profiles'))
        self.calls = []
        self.race = False
        self.app = App(self.cfg, collectors.Env(cmd=self.command))

    def tearDown(self):
        self.tmp.cleanup()

    def command(self, argv, timeout=5, cwd=None):
        self.calls.append(argv)
        self.assertEqual(argv[:5], ['docker','exec','hermes-control','python','-c'])
        request = json.loads(argv[-1])
        with closing(sqlite3.connect(self.path)) as conn:
            if self.race:
                conn.execute("INSERT INTO task_events(task_id,kind,created_at) VALUES('t_draft','claimed',1791896500)")
                conn.execute("UPDATE tasks SET status='running',claim_lock='worker'")
                conn.commit()
            try:
                receipt = apply_action(conn, request['task_id'], request['body'],start_enabled=request['start_enabled'],profiles=request['profiles'])
            except Refused as exc:
                receipt = {'ok':False,'error':str(exc)}
        return 0, json.dumps(receipt), ''

    def action(self, action, **extra):
        revision = self.detail()['task']['revision']
        return self.app.dispatch('POST','/tasks/beacon/t_draft/actions',{}, {'action':action,'revision':revision,**extra})

    def detail(self):
        status, data = self.app.dispatch('GET','/tasks/beacon/t_draft',{},None)
        self.assertEqual(status,200)
        return data

    def update(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute(sql,args)

    def test_draft_progress_and_revision_are_native(self):
        data = self.detail()
        self.assertTrue(data['task']['is_draft'])
        self.assertTrue(data['task']['controls_supported'])
        self.assertEqual(data['task']['revision'],1)
        self.assertEqual(data['events'][0]['kind'],'blocked')
        self.assertFalse(data['start_enabled'])

    def test_assignment_and_brief_edit_preserve_advanced_contract_and_audit(self):
        title = '--help $(touch /tmp/not-run) <img src=x>'
        status, receipt = self.action('edit',fields={'title':title,'assignee':'research','priority':'high','objective':'Check the latest report','acceptance':['Report is cited']})
        self.assertEqual(status,200,receipt)
        data = self.detail()
        self.assertEqual(data['task']['title'],title)
        self.assertEqual(data['task']['assignee'],'research')
        self.assertEqual(data['task']['priority'],'high')
        _, brief = collectors.brief_from_body(data['task']['body'])
        self.assertEqual(brief['risk'],'low')
        self.assertEqual(brief['worker'],'hermes')
        self.assertEqual(brief['acceptance'],['Report is cited'])
        self.assertEqual(data['events'][-1]['actor'],'founder')
        self.assertTrue(data['task']['is_draft'])
        self.assertEqual(len(self.calls),1)

    def test_start_requires_activation_and_confirmation(self):
        self.assertEqual(self.action('start',confirmed=True)[0],403)
        self.cfg.task_start_enabled=True
        self.assertEqual(self.action('start')[0],400)
        self.assertEqual(self.calls,[])

    def test_start_records_same_identity_bounded_runtime_and_one_attempt_limit(self):
        self.cfg.task_start_enabled=True
        status, receipt = self.action('start',confirmed=True)
        self.assertEqual(status,200,receipt)
        self.assertEqual(receipt['task_id'],'t_draft')
        data = self.detail()
        self.assertEqual(data['task']['status'],'ready')
        self.assertFalse(data['task']['is_draft'])
        self.assertEqual(data['events'][-1]['kind'],'promoted_manual')
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT max_runtime_seconds,max_retries FROM tasks').fetchone(),(1800,1))
        # Double submission cannot start or write a second time.
        old = {'action':'start','confirmed':True,'revision':1}
        self.assertEqual(self.app.dispatch('POST','/tasks/beacon/t_draft/actions',{},old)[0],409)
        self.assertEqual(len(self.calls),1)

    def test_worker_claim_race_refuses_without_overwriting_it(self):
        self.race=True
        status, receipt=self.action('edit',fields={'title':'Stale edit'})
        self.assertEqual(status,409,receipt)
        self.assertEqual(self.detail()['task']['status'],'running')
        self.assertEqual(self.detail()['task']['title'],'Check sources')

    def test_running_and_review_tasks_cannot_be_changed(self):
        for state in ('running','review'):
            self.update('UPDATE tasks SET status=?',(state,))
            for action, args in [('edit',{'fields':{'title':'Changed'}}),('hold',{'reason':'Later'}),('archive',{})]:
                self.assertEqual(self.action(action,**args)[0],409)
            self.assertEqual(self.detail()['task']['status'],state)

    def test_hold_then_archive_keep_the_brief_and_history(self):
        self.assertEqual(self.action('hold',reason='Wait for source access')[0],200)
        self.assertEqual(self.detail()['task']['status'],'scheduled')
        self.assertFalse(self.detail()['task']['is_draft'])
        self.assertEqual(self.action('archive')[0],200)
        self.assertEqual(self.detail()['task']['status'],'archived')
        self.assertEqual(self.detail()['task']['body'],self.body)
        self.assertEqual(len(self.detail()['events']),3)

    def test_pending_card_must_be_held_before_editing(self):
        self.update("UPDATE tasks SET status='ready'")
        self.assertEqual(self.action('edit',fields={'assignee':'research'})[0],409)
        self.assertEqual(self.action('hold',reason='Change agent')[0],200)
        self.assertEqual(self.action('edit',fields={'assignee':'research'})[0],200)

    def test_bad_fields_and_unknown_profiles_never_write(self):
        for fields in ({'status':'running'},{'priority':'urgent'},{'assignee':'missing'},{'title':'\x00bad'},{'objective':'ok','acceptance':[]},{'acceptance':['x'*501]}):
            self.assertEqual(self.action('edit',fields=fields)[0],400,fields)
        for body in ({'action':'delete','revision':1},{'action':'archive','revision':True},{'action':'archive','revision':1,'actor':'agent'}):
            self.assertEqual(self.app.dispatch('POST','/tasks/beacon/t_draft/actions',{},body)[0],400)
        self.assertEqual(self.calls,[])

    def test_dependencies_and_high_risk_refuse_start(self):
        self.cfg.task_start_enabled=True
        self.update("INSERT INTO tasks(id,title,status) VALUES('t_parent','Parent','todo')")
        self.update("INSERT INTO task_links VALUES('t_parent','t_draft')")
        self.assertEqual(self.action('start',confirmed=True)[0],409)
        self.update('DELETE FROM task_links')
        self.brief.update(risk='high',worker='codex')
        self.update('UPDATE tasks SET body=? WHERE id=?',(collectors.embed_brief('',self.brief),'t_draft'))
        self.assertEqual(self.action('start',confirmed=True)[0],403)
        self.assertEqual(self.detail()['task']['status'],'blocked')

    def test_capacity_refuses_before_mutation(self):
        self.cfg.task_start_enabled=True
        for index in range(2):
            self.update('INSERT INTO tasks(id,title,status,assignee) VALUES(?,?,?,?)',(f't_active{index}','Active','running','beacon'))
        self.assertEqual(self.action('start',confirmed=True)[0],409)
        self.assertEqual(self.calls,[])

    def test_archive_cannot_release_unfinished_dependent_work(self):
        self.update("INSERT INTO tasks(id,title,status) VALUES('t_child','Child','todo')")
        self.update("INSERT INTO task_links VALUES('t_draft','t_child')")
        status, receipt = self.action('archive')
        self.assertEqual(status,409,receipt)
        self.assertEqual(self.detail()['task']['status'],'blocked')

    def test_native_attempts_heartbeat_errors_and_results_are_read_back(self):
        self.update("UPDATE tasks SET status='running',claim_lock='worker'")
        self.update('INSERT INTO task_runs(task_id,profile,status,started_at,last_heartbeat_at,summary,error) VALUES(?,?,?,?,?,?,?)',('t_draft','beacon','running',1791896400,1791896500,'Checked first source','sk-secretfixture'))
        data=self.detail()
        self.assertEqual(data['task']['latest_run']['attempt_count'],1)
        self.assertTrue(data['runs'][0]['last_heartbeat_at'].endswith('Z'))
        self.assertEqual(data['runs'][0]['error'],'[redacted]')
        self.assertFalse(data['task']['is_draft'])
        self.update("UPDATE tasks SET status='done',claim_lock=NULL,result='Verified both sources'")
        self.assertEqual(self.detail()['result'],'Verified both sources')
        self.assertEqual(self.action('edit',fields={'title':'After completion'})[0],409)

    def test_missing_board_never_invokes_mutation(self):
        status,_=self.app.dispatch('POST','/tasks/missing/t_draft/actions',{}, {'action':'archive','revision':1})
        self.assertEqual(status,404)
        self.assertEqual(self.calls,[])


if __name__ == '__main__':
    unittest.main()
