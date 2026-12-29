# Network

Only SSH and, if you publish the dashboard, HTTPS should be reachable from outside. The
examples use the documentation address `203.0.113.10` and `team.example.com`.

## Ports and sockets

| Listener | Bound to | Used by |
|---|---|---|
| SSH `22` | public | You, deploy scripts, Hermes to runners |
| HTTPS `443` | public, optional | Your reverse proxy in front of the dashboard |
| Team API `8788` | `127.0.0.1` | Local tools, with the bearer token |
| Team API `/srv/the-team/run/team.sock` | unix socket | Reverse proxy |
| Dashboard container `8080` | wherever you publish it; use loopback | Your TLS terminator |
| Hermes dashboard `9119` | `127.0.0.1` | You, through an SSH tunnel |
| Hindsight API `8888` | `127.0.0.1` | API, setup scripts, you through a tunnel |
| Hindsight UI `9999` | `127.0.0.1` | You, through a tunnel |

Reach the loopback services from your computer with a tunnel:

```bash
ssh -N -L 9119:127.0.0.1:9119 -L 8888:127.0.0.1:8888 -L 9999:127.0.0.1:9999 admin@203.0.113.10
```

## Docker networks

| Network | Members |
|---|---|
| `ai-memory` (external) | Hermes and Hindsight, so profiles can reach `http://hindsight:8888` |
| `the-team` (external) | Hermes |
| `hindsight-private` (internal) | Hindsight and its database |

`scripts/install-host.sh` creates the two external networks. Ports published by Docker
skip host firewalls such as `ufw`, so keep the `127.0.0.1:` prefix in the compose files.

## SSH for runners

`scripts/vps-sshd-runners.conf` allows the runner accounts to log in only from loopback and
private address ranges, which covers the Hermes container. It assumes that your main SSH
configuration already limits public logins with `AllowUsers <your-admin-user>`; without
that line it does not stop a runner key being used from outside.

To install it, edit the user names to match yours, keep a second SSH session open, then:

```bash
sudo install -m 644 scripts/vps-sshd-runners.conf /etc/ssh/sshd_config.d/98-the-team-runners.conf
sudo sshd -t && sudo systemctl reload ssh
```

## Outbound

The server needs to reach your git host, your model providers, container registries and the
package registries your tests use. Nothing here restricts outbound traffic.
