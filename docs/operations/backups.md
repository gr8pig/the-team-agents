# Backups

`scripts/the-team-backup.sh` runs nightly at 03:30 (timezone in
`scripts/the-team-backup.timer`). `scripts/deploy-observability.sh` installs it. Files are
encrypted with [age](https://github.com/FiloSottile/age) to a public key at
`/etc/the-team/age.pub`. The private key stays on your computer.

**Losing the private key makes every backup unreadable.** Keep a second copy somewhere safe.

## What is saved

| File in `/srv/the-team/backups/` | Contents |
|---|---|
| `hindsight-<stamp>.sql.gz.age` | SQL dump of the memory database |
| `hermes-<stamp>.tar.gz.age` | `/srv/hermes/data` without `*.log` |
| `office-ideas-<stamp>.tar.gz.age` | Ideas database, agent tokens, office memory (only if the ideas database exists) |

The newest seven of each are kept.

## What is not saved

- `.env` files and other secrets. Keep them in a password manager.
- Office chats and meetings (`/srv/the-team/state/office/`).
- Decision answers, the budget ledger and budget settings (`/srv/the-team/state/`).
- Runner directories. Push branches you want to keep.

Add these to the script if you care about them. Backups sit on the same server, so copy
them elsewhere:

```bash
rsync -av admin@203.0.113.10:/srv/the-team/backups/ ~/the-team-backups/
```

## Run one now and check it

```bash
sudo systemctl start the-team-backup.service
sudo journalctl -u the-team-backup -n 30 --no-pager
```

The script stops at the first error. If a file changes while `tar` is reading it, the run
can end early and skip the later files and the pruning, so check the journal now and then.
The check built into the script only confirms that the dump is encrypted. It does not prove
that you can restore it.

## Restore

Rehearse on a scratch server before you need it. These steps are not covered by the
repository's tests. Run them from the computer that holds the private key, with the backup
files copied to it.

Memory database:

```bash
S=admin@203.0.113.10
ssh $S 'sudo docker compose --project-directory /srv/hindsight stop hindsight'
age -d -i ~/.the-team/age.key hindsight-<stamp>.sql.gz.age | gunzip |
  ssh $S 'sudo docker exec -i hindsight-db psql -U hindsight -d hindsight -v ON_ERROR_STOP=1'
ssh $S 'sudo docker compose --project-directory /srv/hindsight start hindsight'
```

Hermes state (the old directory is kept):

```bash
ssh $S 'sudo docker compose --project-directory /srv/hermes stop && sudo mv /srv/hermes/data /srv/hermes/data.old'
age -d -i ~/.the-team/age.key hermes-<stamp>.tar.gz.age | ssh $S 'sudo tar -xzf - -C /srv/hermes'
ssh $S 'sudo docker compose --project-directory /srv/hermes start'
```

For the office archive, decrypt and unpack it into an empty directory, then copy
`ideas.sqlite3`, `agent-tokens.json` and `memory/` back under `/srv/the-team/state/` with
the services stopped.
