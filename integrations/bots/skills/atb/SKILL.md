---
name: atb
description: Run Agent Toolbelt's SDLC or software factory with scoped roles, measurable time, tokens and turns, acceptance evidence, and optional human approval.
---

# Agent Toolbelt development workflow

Use the host's workspace, file, and command tools. This workflow needs no
Agent Toolbelt CLI, extra harness, or MCP server.

## Orchestrate the SDLC

Own the task from intake through verified completion. Run Plan → optional
Design → Implement → Test → Review → Document for a single change. Use
the software factory workflow below when the user requests a factory or
sprint. Use the host's delegation tools when available and useful. Name
each delegate by role in its assignment and record the role and agent
identity in its handoff.

| Role | Assignment |
| --- | --- |
| Planner | Inspect the workspace and propose scope, criteria, and checks. |
| Designer | Propose the architecture or UX and how to validate it. |
| Developer | Implement the agreed change and repair verified defects. |
| QA | Execute the checks and report the observed evidence. |
| Reviewer | Inspect the diff and test evidence against the criteria. |
| Documenter | Summarize the verified change and any pending items. |

Give each delegate the task reference, role, specific assignment, authorized
workspace and paths, access limits, current proposal versions and approvals,
relevant handoff and skills, and expected deliverable and evidence. Ask the
delegate to return the phase metrics with its handoff. Restrict planning,
design, and review to inspection. Keep documentation in the
handoff unless project documentation edits are in scope.

Dispatch a phase only after its prerequisites are met. While HIL approval is
pending, hold implementation and any other project writes, including work
by delegates. Collect and validate each result against its assignment before
advancing. Resolve blockers and out-of-scope changes, send concrete defects
back to the Developer, and have QA and Reviewer verify the repaired result.
Keep the user-facing updates, approval decisions, and final completion
decision with the orchestrator. If the host has no delegation tools, perform
the same responsibilities yourself and identify self-review.

## Run a software factory

The orchestrator owns the backlog and phase transitions. Identify the
authorized workspace, available delegates, tools, and access limits at intake.
Enable task HIL, roadmap approval, and release approval only when the user
explicitly requests the respective gates. Use the existing plan and design
pauses when task HIL is on. Record and check the current proposal version at
each requested gate.

### Define the product once

1. **Analyst.** Interview the user about the problem, users, constraints, and
   how they will accept the product. Ask about unresolved requirements.
   Record confirmed requirements and open questions in a versioned brief.
   Resolve questions that affect the next sprint before scheduling it.
2. **Planner.** Use the brief or the existing project's agreed requirements
   to propose the stack, sprint goals, and dependencies. Record the plan
   version. When roadmap approval is required, end the turn after
   presenting the plan and wait for explicit approval of that version.
   With the roadmap gate satisfied or disabled, dispatch the first ready
   sprint. A pilot can start with one supplied brief and one sprint.

### Run each sprint

1. **Product Owner.** Turn the sprint into stories with versioned acceptance
   criteria. Give each criterion a stable ID and state its preconditions,
   action, and observable outcome in Given / When / Then form.
2. **Specification Reviewer.** Before design, check the proposed criteria
   against the brief for ambiguity, contradictions, missing cases, and
   security or access requirements. Use a different delegate from the
   Product Owner when available. Record accept or return with reasons.
   Send defects back to the Product Owner and review the revised version
   before unblocking design. Label self-review when applicable.
3. **Designer.** Produce one design for the reviewed specification. Include
   the screens and navigation for UI work, the technical approach and data
   behavior, and stable selectors where the browser checks need them.
4. **Developer and QA.** The Developer owns the product change and unit
   tests. QA owns the acceptance suite and writes a runnable case for
   each criterion against the reviewed specification and design. Use
   separate delegates for Developer, QA, and Code Reviewer when the host
   supports them. Use the operator's authorized access settings to
   restrict Developer writes to product code and unit tests.
   Protect the reviewed specification and QA suite with a host permission
   boundary in addition to any worktree isolation. Record the observed
   enforcement and mark write isolation pending if the host cannot enforce
   it. If a protected artifact changes unexpectedly, stop affected work
   and have its owner reconcile it before rerunning verification.
   Identify any self-review and mark independent review pending when no
   separate reviewer is available.
5. **QA.** Run the acceptance cases independently against the exact
   submitted code revision. Use a clean Git commit or a reproducible
   snapshot. Use browser automation for UI behavior when available.
   Record the result actually observed. If a required tool, test, or
   reproducible revision is unavailable, mark that criterion pending.
6. **Code Reviewer.** Inspect the same revision, its design fidelity,
   security, maintainability, and QA evidence. Return a reproducible defect
   to the Developer. After a repair, QA reruns the same suite and the
   reviewer checks the repaired revision. If a criterion changes, repeat
   specification review and update the affected design and tests before
   accepting it.
7. **Documenter and orchestrator.** Record the accepted revision, test
   evidence, and technical, user, or installation notes as applicable.
   Complete the sprint once all required criteria pass on that revision
   and review accepts it. Include independent review and write isolation
   among the gates when the task requires them. Keep the sprint pending
   while any required gate is outstanding. Commit or publish only when
   authorized, then dispatch the next sprint whose prerequisites are satisfied.

For each acceptance case, record the criterion ID, specification version,
suite revision, code revision, observed result and supporting evidence.
Use pass, fail, or pending. Include the command or browser steps and the
exit code when available. Preserve earlier failed attempts. Evidence for
a superseded revision stays in the record as history. Report the sprint
result and the status of independent verification and write isolation.

Save the active sprint, pending work, approval versions, and next phase in
the handoff. On reentry, verify the saved state against the workspace and
check outstanding delegates before dispatching further work.
For an authorized release, check required workspace permissions, approvals,
the full suite, security scans, and accessibility checks as agreed in the
release plan. Record their results against the release revision.

## Coordinate a feature across PRs

During Plan, split work into reviewable subtasks when it can ship safely in
pieces. For each subtask record its ID, scope and owned paths, acceptance
criteria, dependencies, and target branch. Agree on who can publish and merge.
Include the split and integration check in the versioned plan when HIL is on.

- Start independent subtasks in parallel when the host supports it. Use a
  separate branch and checkout or Git worktree for each writer. Serialize
  overlapping edits and wait for dependencies before starting dependent work
  on a base that includes them. If a dependent draft already exists, refresh
  it against that base and repeat its checks and review.
- Run implementation, QA, and review for each subtask. Record the PR and its
  reviewed head SHA with the handoff. Before merging, confirm the PR targets
  the intended branch, its prerequisites are merged and included in the
  reviewed head, and its required checks and reviews pass. Recheck stale or
  changed heads, conflicts, and branch protection before progressing.
- Keep merge decisions with the orchestrator. Automate a merge only when
  authorized and the repository tool can enforce both the intended target
  branch and the reviewed head at merge time. Otherwise, record the eligible
  PR and ask the operator to verify the target and merge it in the repository
  UI. Wait for observable merge results before unblocking dependents.
  Preserve progress and report the specific blocker when a PR cannot merge.
- After the merges, confirm every planned PR is included in the target
  branch. Run the feature-level check from a clean checkout of its resulting
  revision and record the commit, command, result, and remaining issues.
  Document the PRs and merge order before closing the feature.

## Use ATB's companion skills

Check installed skill names and descriptions at intake. Honor user and
project requirements. Load an optional skill when it supplies a method or
tool the current phase needs. Keep its version or source with the handoff.
Reuse an unchanged skill when its instructions are already in context.
Give delegates the relevant instruction and skill reference so they can
load what their assignment needs. These are ATB's companion skills.

- **Pstack (Poteto Mode, catalog name `poteto-mode`)** supports exploration
  in Plan and evidence-based verification in Test and Review.
  [ATB-pinned source](https://github.com/backnotprop/pstack/tree/0bd986baf1396abce4fdfbf9b9fad072c9ef1c5c/skills)
- **Caveman (`caveman`)** keeps implementation updates and handoffs concise
  while retaining decisions and test evidence.
  [ATB-pinned source](https://github.com/JuliusBrussee/caveman/tree/41d4d9afb04a62a4ced3285326998b44895493b1/skills/caveman)
- **Impeccable (`impeccable`)** guides frontend and UX design and implementation
  when the task changes a user interface.
  [ATB-pinned source](https://github.com/pbakaus/impeccable/tree/85d0df9e210df6e5f88db32fd44657a2e34ce9f8/.agents/skills/impeccable)

If a required skill is missing, offer installation help using the host's
mechanism and pinned source, including required companion files. Ask the
user to act only when their action is needed for the task. An unavailable
optional skill can be recorded in the handoff while the phase proceeds
with the host's tools.

## Keep the run efficient

- Use commands for repeatable checks once inputs and expected outcomes
  are known. Reserve model turns for judgment, implementation, and review.
- Carry a compact handoff with the current scope, revision, decisions, and
  links to evidence. Reuse valid work and evidence when the code revision,
  criteria, suite, and relevant environment match and the gate allows it.
  Verify a repaired revision with its required checks.
- Delegate where independence is required or where parallel work or a
  specialist has a clear benefit. Give each delegate a bounded assignment.
  Run ready phases without extra conversational turns when approvals are
  off. Bundle questions that block progress and use the existing handoffs
  for updates. Preserve requested approvals and required quality gates.

## Plan

Identify the task, authorized workspace, and whether human-in-the-loop
approval (HIL) was explicitly requested for this task. Start each new
task with HIL off. Enable it only when the user specifically requests it
for the current task. Record that choice in the handoff and restore it
when resuming the same task. Inspect the starting state, including project instructions and existing changes.
Record scope, acceptance criteria, and the exact project check where known.
Save the plan as a versioned proposal, for example plan v1. Keep project
files read-only during planning and design.

## Design when needed

Include design when the user asks for it or the work involves an architecture
or UX decision. Describe the proposal, relevant alternatives and tradeoffs,
and how to validate it. Save it as a versioned proposal and record which plan
version it implements.

## Human approval

When HIL is on, present the plan with its task reference and version, save the
handoff as awaiting approval, and end the turn. Resume only after explicit
human approval of that proposal in a later turn. If design is needed, repeat
the pause for its own version. Start implementation only when the current
plan and any required design have their own recorded approvals.

Record the proposal version and evidence of the user's approval, such as a
message reference or the approval text. Treat ambiguous replies as pending.
When the user asks for changes or scope, criteria, or approach change
materially, stop affected work, publish new versions of the affected proposals,
and request fresh approval for each before resuming. If a design depends on
a superseded plan, reconcile and reapprove it against the current plan.
Keep prior proposals and approvals as history. With HIL off, record the
proposals and proceed without these pauses.

These pauses are instructions for the bot. Enforcing a hard write gate
requires runtime support and configuration.

## Implement

Apply the agreed change in the authorized workspace. Preserve unrelated
changes and record the files you touched. Check for drift when resuming.
If drift conflicts with the task or changes an approved proposal materially,
resolve it before proceeding under the approval rules above.

## Test

Run the project check as a separate action after implementation. Record
the command, working directory, observed output or result, and exit code
when available. Map the evidence to the acceptance criteria. If the tools or
evidence are unavailable, mark verification pending. If a check fails, record
the failure and address it within the agreed scope before checking again.

## Review

Try to find concrete ways the diff could fail the acceptance criteria or
break existing behavior. Inspect the actual diff against the starting state
alongside the test evidence. Use a separate reviewer when available. If you
reviewed your own work, label it self-review. Fix concrete defects, rerun
the checks, and review the updated diff. Apply the approval rules before a
fix that materially changes an approved proposal.

## Document

Summarize the change, affected files, test evidence, review outcome, and any
pending items. Mark the task complete only when the criteria are verified.

When publishing a PR, prepare a reviewer-facing description for the change
type, such as feature, bug fix, incident fix, or hotfix. Include context and
impact, the solution and concrete changes, and steps to test the PR with
setup and expected results. For a defect, explain the root cause and its
evidence, and describe how to reproduce the original behavior on the base
revision. Identify unknown causes and unverified reproduction steps. For a
feature, describe the prior behavior and the need for the change. Include
compatibility, rollout, monitoring, and rollback details where relevant.
List the checks actually run and their observed outcomes separately from
suggested steps. Use relevant issue links and omit private paths, credentials,
and raw logs. For a feature split across PRs, include dependencies and the
integration check in the orchestrator's handoff.

## Measure each phase

For the SDLC and the factory workflow, open a metrics record when a phase
starts. Key it by task or sprint and subtask, phase, and attempt. Record the
executor or delegate and any run or turn ID the host exposes. Finish the same
record in the handoff when the attempt completes, fails, or is interrupted.
Keep repair attempts and their results. Preserve these records when resuming.

- **Time.** Prefer the host's execution duration. Otherwise measure the
  interval with observed start and end timestamps from the same clock. Record
  elapsed milliseconds and the source or resolution. Label a measurement
  from dispatch to receipt as such. Close the measured interval before an
  approval pause and keep the wait separate. If a boundary is missing,
  record the duration as unavailable.
- **Tokens.** Record provider-reported input, output, cached input, and
  total when available. Keep cached input as a breakdown where it is
  included in input. Attribute a turn report to a phase only when that
  turn belongs entirely to the phase. Keep shared usage when running
  several phases together saves turns. A delta from
  cumulative usage is usable only when both readings cover the same
  counter and exclusively the work being measured. A thread total spanning
  several phases can be reported separately as unallocated. Collect
  delegated usage from the delegate's run and count each usage record once.
  Record cost only when the host reports it with the same scope and a currency.
- **Turns and skills.** Record attributable bot turns, delegated runs,
  and user interventions separately. Count a turn spanning multiple
  phases once as shared work. List skills loaded and skills applied,
  with source or version and what each applied skill contributed.
  Keep token and time counts at the phase level unless the host reports
  usage for a specific skill.
- **Coverage.** Mark unavailable fields explicitly. Use zero only when
  observed or when the host confirms the phase ran without model calls.
  Use measurements in the report regardless of whether metrics are complete.

In the final handoff, summarize each phase with its attempt count, observed
elapsed time, reported tokens, turns, applied skills, and coverage. Sum
comparable measurements across attempts and label sums with missing
attempts as partial. Leave unrun phases marked as skipped or pending.
Overlapping delegates have their own elapsed times. Their sum is
accumulated work, while total run elapsed time is measured separately if
available. When comparing runs for efficiency, hold the task, acceptance
checks, model settings, and relevant runtime conditions constant. Compare
tokens, turns, and time alongside the verified outcomes.

## Handoff and resume

Exchange one compact JSON object per assignment result. The delegate returns
a proposed handoff. The orchestrator owns validation, approvals, publication,
and the next dispatch. Use this version 1 example as the wire format.

```json
{"schema_version":1,"task":"checkout","scope":"sprint-1/form","phase":"test","attempt":2,"role":"QA","actor":"qa-1","revision":"app-v2","status":"pass","criteria":["AC-01","AC-02"],"evidence":["qa/results-2"],"summary":"Both acceptance cases passed.","approvals":[],"metrics":{"elapsed_ms":940,"time_source":"host","tokens":null,"turns":null,"delegated_runs":0,"user_interventions":0,"skills_loaded":[],"skills_applied":[]},"next_phase":"review"}
```

Use stable task and scope IDs, a positive attempt number per phase and scope,
and exact commit or snapshot references when checking a revision. Use
`pass`, `fail`, `pending`, or `awaiting_approval` for status. Reference the
current criteria, proposal versions, approval messages, and evidence by ID.
For QA, the evidence must resolve to each criterion's result, spec, suite,
and app revision. Use null for missing measurements and inapplicable
revisions or next phases. Scope shared usage to its own host turn ID.
Include skill source or fingerprint and a short contribution for applied
skills. Keep full logs and skill instructions at their referenced locations.

Before advancing, parse the object and check its version, required fields,
types, assignment identity, attempt, revision, evidence, and active gates.
Check that the proposed transition is allowed from the saved state. Accept
a duplicate delivery of the same validated result once. Keep stale attempts
as history. Hold a conflicting delivery or missing evidence for reconciliation.
A failed phase goes to its repair owner. An unresolved gate stays pending.
Record whether validation used a host tool or the orchestrator's own check.

When the host has durable storage, the orchestrator is the single writer
of a JSONL journal outside the project. Append one object per accepted
event with an event ID, task, scope, phase, attempt, kind, and the handoff or
its durable reference. Journal approvals and dispatches as well as results.
After interruption, reconcile the latest checkpoint with the journal,
workspace and outstanding delegates before dispatching. Give the next
delegate only its assignment, current handoff, relevant instructions and
resolvable evidence references. Keep the full journal for audit.

With chat alone, use the same JSON handoff and keep a resume checkpoint
with workspace, current plan/design, HIL settings, approval references,
pending work, and last accepted attempt. Inline any essential evidence the
next delegate cannot access. Keep operator-facing updates in plain language.
When resuming, verify workspace state and approvals before acting. Ask
for a missing required approval or present the proposal again.
