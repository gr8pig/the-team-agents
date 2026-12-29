# Human gates

The things an agent must not do on its own. Everything not listed here is expected to be automatable.
The rows below are invented examples: replace them with your own.

| # | Gate | Why it is human | Clear it with | Status |
|---|---|---|---|---|
| G1 | Chat bot token | Needs your own account with the chat provider | Create the app and put the token in `/srv/hermes/.env` | open |
| G2 | Model spend budget | Spending money | Set the daily and per-run caps on the Budgets page | closed |
| G3 | Production deployment | Changes what real users see | Approve the pull request and run the release yourself | watch |
| G4 | External system access | Credentials for a third-party system | Create a read-only credential and record where it is stored | pending |
| G5 | Sending messages | Speaks on your behalf | Review the draft and send it yourself | open |
| G6 | Destructive data changes | Cannot be undone | Approve a written plan with a restore step | open |
| G7 | Publishing research claims | Public statements need an author | Check the evidence links, then publish | watch |
| G8 | Starting tasks from the board | Starts paid model work | Set `TEAM_TASK_START_ENABLED=true` in the API env file | pending |

Notes: G1 is optional; the platform runs without a chat front end.
