---
name: atb
description: Run a software change through Agent Toolbelt's plan, optional design, implementation, test, review, and documentation phases, with optional human approval.
---

# Agent Toolbelt development workflow

Use the host's workspace, file, and command tools. This workflow needs no
Agent Toolbelt CLI, extra harness, or MCP server.

## Orchestrate the SDLC

Own the task from intake through verified completion. Run Plan → optional
Design → Implement → Test → Review → Document. Use the host's delegation
tools when available and useful. Name each delegate by role in its assignment
and record the role and agent identity in its handoff.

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
relevant handoff and skills, and expected deliverable and evidence. Restrict
planning, design, and review to inspection. Keep documentation in the
handoff unless project documentation edits are in scope.

Dispatch a phase only after its prerequisites are met. While HIL approval is
pending, hold implementation and any other project writes, including work
by delegates. Collect and validate each result against its assignment before
advancing. Resolve blockers and out-of-scope changes, send concrete defects
back to the Developer, and have QA and Reviewer verify the repaired result.
Keep the user-facing updates, approval decisions, and final completion
decision with the orchestrator. If the host has no delegation tools, perform
the same responsibilities yourself and identify self-review.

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

Check the host's installed skills at intake. Load and pass along the relevant
instructions before assigning or running a phase. These are ATB's defaults,
adapted to the bot's SDLC phases.

- **Pstack (Poteto Mode, catalog name `poteto-mode`)** supports exploration
  in Plan and evidence-based verification in Test and Review.
  [ATB-pinned source](https://github.com/backnotprop/pstack/tree/0bd986baf1396abce4fdfbf9b9fad072c9ef1c5c/skills)
- **Caveman (`caveman`)** keeps implementation updates and handoffs concise
  while retaining decisions and test evidence.
  [ATB-pinned source](https://github.com/JuliusBrussee/caveman/tree/41d4d9afb04a62a4ced3285326998b44895493b1/skills/caveman)
- **Impeccable (`impeccable`)** guides frontend and UX design and implementation
  when the task changes a user interface.
  [ATB-pinned source](https://github.com/pbakaus/impeccable/tree/85d0df9e210df6e5f88db32fd44657a2e34ce9f8/.agents/skills/impeccable)

If a relevant skill is missing, offer to help install it with the host's
supported mechanism. Ask the user to enable or install it when the host
requires user action. Use its pinned source and include any companion files
and dependent skills it needs. If installation is unavailable or the user
declines, continue with the SDLC steps here and record the missing skill.
Skill installation and host permissions are separate from task HIL.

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

## Handoff and resume

After each phase, record the task reference, workspace, current phase and
status, decisions, evidence, and next step. Include the current plan and
design versions, their approval states, and references to earlier versions.
Keep the full proposal history and approval evidence in host-provided
persistent storage when available. Keep bookkeeping outside the project
files unless the user authorized it there. With chat alone, return a
self-contained resume summary with the current proposals, approval evidence,
and the location or chat history of previous versions. The user can provide
that summary in a later turn.

When resuming, restore the handoff and check the workspace and approvals
before taking action. If a required approval or proposal cannot be verified,
ask for the missing record or present the proposal for approval again.
