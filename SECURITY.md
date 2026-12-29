# Security

## Reporting a problem

Please use GitHub's private vulnerability reporting (the **Security** tab, then
**Report a vulnerability**). Do not open a public issue for a security problem.

## Before you self-host

This platform runs AI agents that execute commands on a server you own.

- Never expose the Team API to the internet. It binds to loopback and a unix socket;
  put your own authenticated reverse proxy in front of the dashboard.
- Run workers under low-privilege accounts with no production credentials.
- Never give the control plane the Docker socket.
- Keep a human approval step for anything that reaches production.

See [docs/architecture/threat-model.md](docs/architecture/threat-model.md).
