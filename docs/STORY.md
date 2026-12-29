# Three months with The Team

*The timeline and the failures below come from the project's working journal. Project
names are fictional stand-ins, and the closing "ordinary Tuesday" is an illustrative
composite, not a log.*

## September: one server, one very long day

The starting point was a familiar mess. Several coding assistants on one laptop, each
with its own memory, none aware of what the others had decided last week. The laptop
had to stay open for anything to happen.

The first version of The Team moved all of it to a single small VPS in one long day:
a shared memory service, a control plane with one profile per project, unprivileged
runner accounts that do the actual work, and a dashboard that reads on a phone.

Then it was attacked, on purpose, the same evening. That was humbling:

- the low-privilege worker account could read the control plane's token;
- "create task" had never worked, and reported success anyway;
- a key meant only for a port-forward tunnel could open a full shell.

All three were fixed that day. The habit that stuck was that **a feature is not done
until something has tried to break it**, and that a journal entry has to carry the
command that proves it.

## Late September: showing the work

With several projects running, a list of jobs stopped being enough. The dashboard was
rebuilt around projects and their business areas, and each piece of work got a page
that reads top to bottom: brief, plan, execution, output, verdict.

Two measurements along the way changed the design. Task ids and run ids did not
overlap, so there was no honest way to join them; the screen showed two lists and said
why. And the mandatory second-model review had never actually been invoked from the
run path, so the reviews page showed **zero** instead of a tick.

## October: the questions come to you

Agents do not mostly fail by writing bad code. They fail by guessing. So questions that
need a human became a first-class thing: a decision register per project, answered from
the dashboard. An answer is recorded and never executed by itself.

On the busiest project it grew from about sixty open questions to several hundred
entries, and clearing it became the most useful twenty minutes of the day.

Around the same time the dashboard grew an **office**: the agents as colleagues on
floors, each with a desk, a conversation, a memory you can inspect, and a daily floor
journal. It started as a bit of fun and became the fastest way to see who was stuck.

## November and December: making it cheap and dull

The last stretch was about running costs and boring reliability: per-project budgets
with reservations before a run starts, work queued for off-peak pricing, unknown costs
shown as unknown rather than as free, and task controls that refuse to act on a card
that changed underneath you.

## An ordinary Tuesday

07:40. The phone shows three things waiting. Harbor's agent wants to know whether a
renewal notice should go out 60 or 90 days ahead. Beacon's reviewer has blocked a
claim because the benchmark it cites cannot be checked. Lumen is simply done.

07:46. Two answers and one "drop the claim". Coffee.

12:10. A job that was queued overnight has a branch waiting. Tests pass; the diff is
small; main is untouched, because the runner only pushes agent branches.

17:30. The office view shows one floor quiet for two days. Its floor journal says why:
it is waiting on a credential that only a human should hand out. Fair enough.

Nothing shipped itself. That was the point.
