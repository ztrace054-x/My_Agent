# Private personal project review

SORA's cybersecurity workflows are unchanged. This separate owner-only
feature reviews existing project Memory and, for an explicitly selected
security workspace, a limited view of its durable assessment tasks. It never
dispatches a provider or tool, edits a plan, schedules a reminder, or takes an
external action.

## Keep goals, decisions and task progress in Memory

Use the existing local Memory CLI and an exact project slug (or an existing
workspace UUID). The CLI still asks for the content privately and requires
`--confirm`. No task or date is inferred from a chat. For example:

```sh
python -m app.conversation.memory_cli create goal launch --project studio --confirm
python -m app.conversation.memory_cli create decision materials --project studio --confirm
python -m app.conversation.memory_cli create task catalog --project studio --confirm \
  --priority high --plan-state open --due 2027-02-16T17:00:00+06:00
python -m app.conversation.memory_cli update <record-id> --version 1 --confirm --plan-state done
```

On a scoped goal or task, `--plan-state` is `open`, `in_progress`, `blocked`,
or `done`. Priority is `low`, `normal`, or `high`. The first planning edit
defaults omitted fields to open, normal and no deadline; subsequent revisions
preserve omitted fields. `--clear-due` removes a deadline. Deadlines require
an explicit timezone and are stored as UTC instants, separately from record
expiration. A past date can be recorded to track an overdue task. A deadline
never deletes, expires or executes the task. Legacy tasks without metadata
are counted as untracked.

Structured planning records cannot use `--share-with-model`. Existing
version checks, expiration, revision history and confirmed deletion apply.
The migration adds one optional field to existing Memory, not a second
task database. Assessment task state remains in its existing planner.

## Request a local review

In Workspaces, open **Private project review** and enter the exact project
slug or workspace ID. The UI sends an explicit project selection and shows
the review outside chat. API clients can POST to `/api/v1/productivity/review`
with the existing owner session, Origin and `X-MY-Agent: 1` checks. Example
request bodies follow.

```json
{"query":"Project progress @project:studio"}
{"query":"পরের কাজ কী? @project:studio"}
{"query":"¿Qué decidimos? @project:studio"}
```

The exact English, Bengali and Spanish review phrases are intentionally
limited. Multiple project tags, unsupported instructions and missing scope
are rejected. An explicit project always wins. For a tag-free follow-up you
may supply an existing conversation UUID as `conversation`. SORA uses only
its latest owner message, only if that turn is complete, the message is no
more than 30 minutes old, and it was a recognized review with an explicit tag. Unrelated,
ambiguous, future-dated, stale, or unfinished anchors do not carry scope.
Assistant text is ignored. The review does not append its output to chat or
send either the anchor or the review to a provider. Use an explicit project
tag if no suitable conversation anchor exists.

Progress shows observed task counts and up to six recent records of each
kind, with source, revision and update time. Decisions are the current
non-expired owner records, not reconstructed from chat. The next-action
view selects only among explicitly open or in-progress unexpired tasks:
overdue tasks first, then higher priority and earlier deadlines. It suggests
reviewing a blocked task or recording a next task if none is actionable.
Counts describe recorded work, not inferred completion.

An exact security workspace UUID adds only bounded assessment-plan IDs,
states and goals. It rechecks the current assessment permissions and
omits expired, revoked or superseded grants. It does not read checkpoint
outputs, infer authority, or start or approve an assessment. Personal
project slugs never resolve to security workspaces by name.

The offline fixture covers 16 English, Bengali and Spanish API cases plus
dates, approval boundaries, and backup schema validation. The previous
revision had no project review endpoint. These cases measure the supported
phrases and state handling, not open-ended language understanding.
