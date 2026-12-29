# Memory and context

There are several stores, and they are not interchangeable.

| Store | Holds | Written by | Read by |
|---|---|---|---|
| Hindsight banks | Long-term memory extracted by an LLM | Hermes profiles | Hermes profiles; the dashboard shows bank health and counts |
| Task boards | Tasks, comments, events | Hermes, and the API for drafts and actions | Agents, dashboard |
| Run records (`runs/<task>/`) | Task, result, logs, budget | `agent-job` | Dashboard, you |
| Office working notes and floor journals | Short notes and daily summaries | The API | Dashboard, office worker |
| Office chats and colleague ideas (SQLite) | Threads, meetings, suggestions | API and office workers | Dashboard, office workers |
| Decision answers | Your replies to `decisions/` questions | The API | Dashboard |

Your code, tests and documents remain the source of truth. Treat memory as a hint that may
be stale.

## Long-term memory (Hindsight)

[Hindsight](https://github.com/vectorize-io/hindsight) is third-party software, run from
`docker/hindsight` with its own PostgreSQL database. Embeddings and reranking run locally
in the container. Fact extraction calls an LLM API, which costs money and sends the text
to that provider.

Each Hermes profile points at one bank through its `hindsight/config.json`. The bank named
in the profile's `SOUL.md` and the one written by the deploy script should match; check
this when you add or rename a profile.

A bank is a way to keep projects' memories apart. It is not an access-control boundary:
anything that can reach the Hindsight port can ask for any bank.

## Execution plane

Runners do not use memory. The prompt is built only from the task contract: objective,
acceptance criteria, paths, test commands and a few fixed rules. `result.json` records
`memory_retained: false`. The task schema accepts a `memory` block, but the runner does not
act on it. Anything a coding agent must know has to be in the task or in the repository.

## Office memory and search

Office notes and journals are files under the API's state directory. "Long-term" notes
there are stored locally and labelled with a bank name; they are not written to Hindsight.

Office search and the brief given to an agent before a chat turn rank these records with a
keyword algorithm (BM25). No model is called. An agent sees its own notes plus project
records, and the coordinator sees every project but not colleagues' private notes. This is
a relevance filter, not an authorization boundary.

## What not to put in memory

`policies/policy.yaml` lists it: secrets, personal data, customer data, raw tool traces,
unverified numbers and half-finished thoughts. That list is guidance to agents. Nothing
filters what a Hermes profile retains, so review your banks.
