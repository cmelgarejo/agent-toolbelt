---
name: atb
description: Run a software change through Agent Toolbelt's plan, optional design, implementation, test, review, and documentation phases, with optional human approval.
---

# Agent Toolbelt development workflow

Use the host's own workspace, file, and command tools. This workflow needs no
Agent Toolbelt CLI, extra harness, or MCP server. Run phases yourself or
delegate them in order when the host supports delegation. Give delegates the
current handoff and only the access needed for their phase. Keep ownership of
phase transitions, approvals, and evidence.

## Plan

Identify the task, authorized workspace, and whether human-in-the-loop
approval (HIL) is enabled. Use the user's setting, defaulting to off. Inspect
the starting state, including project instructions and existing changes.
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
