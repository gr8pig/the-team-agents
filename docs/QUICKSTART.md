# Quickstart: the demo on your laptop

The demo runs the Team API and the dashboard on your own computer. It uses **fictional
data**, makes **no model calls** and needs **no API keys**, server or Docker. No agent runs.

## Requirements

- Python 3.11 or newer
- Node 22.18 or newer, with npm

## Start

From the repository root:

```bash
./quickstart.sh
```

The first run installs the dashboard's npm packages. Then open <http://localhost:3012>.
Press `Ctrl-C` to stop.

If a port is taken, choose others:

```bash
API_PORT=9001 UI_PORT=3100 ./quickstart.sh
```

### The same thing by hand

```bash
# terminal 1: the API with demo data, on 127.0.0.1:8799
python3 demo/run_demo.py --port 8799

# terminal 2: the dashboard on http://localhost:3012
cd surface/ui
npm ci
npm run dev
```

The dashboard forwards `/api/team` to `http://127.0.0.1:8799`. If you start the API on
another port, run `TEAM_API_URL=http://127.0.0.1:<port> npm run dev`.

## What to look at

The header may show "Live — agents commit". That label describes the page type on a real
installation. Nothing in the demo runs or commits.

| Page | Path | What it shows |
|---|---|---|
| Overview | `/` | What needs a person, host load, running work and recent events |
| Office | `/office` | The agents as workers on floors, one per project. See [the office view](office.md) |
| Work board | `/work` | Tasks and run results across projects, and the daily budget |
| Agents | `/roster` | Profiles, their responsibilities and the runner accounts |
| Task plan | `/tasks` | Task cards by stage: draft, queued, working, completed |
| Runs | `/runs` | Runner jobs and their logs |
| Reviews | `/reviews` | How often a second model actually reviewed a run |
| Memory | `/memory` | Memory banks and their sizes |
| Gates | `/gates` | Steps only a person may clear ([GATES.md](../GATES.md)) |
| Projects | `/projects` | One card per project; open one for its areas, work and decisions |

Services the demo does not have, such as Docker containers and the memory service, are
answered by stand-ins inside the demo. Starting a task stays switched off. A good first tour: the overview, then
`/projects/harbor/decisions` to answer a question, then the office. Press `⌘K` or `Ctrl+K`
to search. `/office?demo=1` shows a sample office that needs no API.

## Add your own project

The list of projects is [`projects.yaml`](../projects.yaml). Its shape is defined in
[`schemas/registry.schema.json`](../schemas/registry.schema.json).

1. Add an entry under `projects:`, or replace the examples. Keep the indentation of the
   existing entries: the file is read by a small parser that does not support all of YAML.

   ```yaml
     - id: myapp
       name: My App
       tagline: "What it is, in one line"
       status: active          # active | planned | archived
       kind: product           # product | research-programme | studio | subproject
       roots: [~/code/myapp]
       repo: {remote: "git@github.com:your-org/myapp.git", default_branch: main}
       board: myapp
       bank: myapp
       profile: myapp
       runner: null            # or run-myapp
       links: []
       subprojects: []
   ```

   All of these fields are required. `domains`, `parent` and `ops_surface` are optional.

2. Describe its agent in `profiles/myapp/SOUL.md`. The first heading becomes the role, the
   first paragraph the summary, and a line containing ``Hindsight bank: `myapp` `` names
   the memory bank. `profiles/harbor/SOUL.md` is an example.

3. Regenerate the dashboard's copy of the registry, which draws the sidebar:

   ```bash
   python3 scripts/gen-project-nav.py          # writes surface/ui/src/registry.generated.ts
   python3 scripts/gen-project-nav.py --check  # exit 1 if it is out of date
   ```

4. Restart the demo.

Optional: add open questions in `decisions/myapp.json` (see `decisions/harbor.json`) and
an icon for the project in `surface/ui/src/nav.ts`. Some tests expect the example project
ids.

On a server, [deploying](DEPLOY.md#8-projects) creates the board, memory bank and profile.

## Next

- [Deploy it on your own server](DEPLOY.md)
- [How it works](architecture/overview.md)
