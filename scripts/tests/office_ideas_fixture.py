"""Isolated real API for browser acceptance; native Kanban is the only mutation fake."""
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'surface/api'))
from collectors import Config, Env
from team_api import App, build_tcp


class DraftOnlyEnv(Env):
    def __init__(self):
        self.tasks = {}

    def run_cmd(self, argv, timeout=30, cwd=None):
        if 'kanban' not in argv or 'create' not in argv or '--idempotency-key' not in argv:
            raise RuntimeError('fixture refuses non-draft operations')
        if argv[argv.index('--initial-status') + 1] != 'blocked':
            raise RuntimeError('fixture refuses execution')
        key = argv[argv.index('--idempotency-key') + 1]
        self.tasks.setdefault(key, 't_fixture_' + str(len(self.tasks) + 1))
        return 0, json.dumps({'task_id': self.tasks[key]}), ''


with tempfile.TemporaryDirectory(prefix='team-ideas-browser-') as isolated:
    cfg = Config(root=isolated, projects_path=str(ROOT / 'projects.yaml'),
                 profiles_dir=str(ROOT / 'profiles'), token='fixture-owner', port=0)
    tokens = Path(cfg.idea_agent_tokens)
    tokens.parent.mkdir(parents=True)
    tokens.write_text(json.dumps({'harbor': 'fixture-harbor', 'ledger': 'fixture-ledger',
                                 'research': 'fixture-research'}))
    app = App(cfg, DraftOnlyEnv())
    server = build_tcp(cfg, app)
    print(json.dumps({'url': 'http://127.0.0.1:' + str(server.server_port)}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
