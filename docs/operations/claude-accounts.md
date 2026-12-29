# Claude sign-ins

Claude work can use a Claude subscription through the official Claude Code CLI, instead of
an API key or a cloud provider.

## One account

1. Create a token on your computer with `claude setup-token`.
2. Put it in the `agent.env` of each runner or office worker as `CLAUDE_CODE_OAUTH_TOKEN`,
   together with `TEAM_CLAUDE_PROVIDER=claudeai`. Keep the file readable only by that user
   and root.

`runners/lib/claude_subscription.py` then runs one Claude request at a time across everyone
sharing the state directory, refuses competing API keys or providers and
`bypassPermissions`, and stops on usage limits or sign-in errors until you
[clear the hold](runbook.md#claude-subscription-hold).

Use only your own account, within the terms Anthropic sets for your plan.

## Several accounts for the office

`policies/claude-accounts.json` can bind office floors to different sign-ins. It holds
account names and paths, never tokens.

- Each account has a `state_dir`, an `env_file` with its token, and a `daily_turn_cap`.
- `floors` maps a floor id from `profiles/roster-metadata.json` to an account. Floors not
  listed use `default_account`.
- Run one worker per account: `office-claude-worker.py --loop --account <name>`, as a copy
  of `the-team-office-worker.service`.

On a deployed server the file is looked up at `/srv/the-team/policies/claude-accounts.json`
(or `TEAM_CLAUDE_ACCOUNTS_FILE`). The deploy scripts do not install it there, so copy it
yourself if you use more than one account.
