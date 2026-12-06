# Run Agent Toolbelt with a bot

The [atb skill](skills/atb/SKILL.md) uses the bot's own workspace and tools.
Its folder and YAML frontmatter follow the repository's
[existing skill convention](../../skills/implement/SKILL.md). The
[MCP bridge](README.md) is useful when a bot needs to inspect a run created
by the ATB CLI. The CLI implements persistent approval gates with
`--human-review` and `atb approve RUN --log LOG`. The skill's HIL pauses
depend on the bot following the instructions unless the host enforces them.

## Install

- **OpenMausBot on a VPS.** Open the test bot's profile and go to **Skills**.
  Import by pasting the entire `SKILL.md`, including the frontmatter, then
  review and enable `atb`. For a shared library import, enable
  `features.skillsLibrary` in the server config according to the host docs,
  then enable and assign the skill to the test bot. Give that bot file and
  command access to the fixture on the machine where its tools run. Ask it
  to use `atb` by name. [OpenMausBot skills documentation](https://docs.openmausbot.com/docs/features/skills)
- **Grok Bot.** Use the documented private-skill workflow. Paste the skill
  text into chat and ask the bot to save the procedure as a private skill
  named `atb`. Inspect what was saved, enable it for the current bot under
  **Connect apps → Private skills** if needed, and invoke it by name in a new
  thread. Check that the saved instructions retain the phases and both
  approval rules. The documented save flow is the basis for this adaptation.
  [Grok Bot skills documentation](https://docs.grok.com/grok-bot/skills-routines-and-automations)

## Companion skills and delegation

Use the host's skill catalog to enable Pstack (Poteto Mode), Caveman, and
Impeccable as applicable. The skill links the sources pinned in
[ATB's configuration](../../atb.toml). Import companion files and dependent
skills when the upstream instructions require them. On a host that only
saves skill text, ask the operator for help if those dependencies are needed.

When the host offers delegation, the skill assigns named SDLC roles and
the orchestrator checks the handoff before starting each dependent phase.
Record each delegate's role, scope and evidence in the test transcript. On
single-agent hosts, confirm the same phases run and review is identified as
self-review.

## Factory pilot in OpenMausBot

Enable the same `atb` skill on the orchestrator. Use a fresh, disposable
workspace and the host's native delegation, file, command, and browser
tools. Assign Developer, QA, and Reviewer to distinct delegates and
record their identities in the handoff. Give QA and Reviewer read access
to the exact app revision. Make the local fixture reachable from QA's
browser and keep the QA suite in its authorized storage. This pilot
needs no ATB CLI.

Paste this into a new thread with the orchestrator:

> Use `atb` to run a factory pilot for a local form with one name field
> and a submit button. Set up a disposable workspace. This is a local
> exercise with synthetic data.
>
> - **AC-01.** Given an empty name field, when I submit the form, then I
>   see a required-field error and no success message.
> - **AC-02.** Given I enter `Ada`, when I submit the form, then I see
>   `Saved` and no required-field error.
>
> Write the versioned spec from these criteria. Have a separate
> Specification Reviewer check it for ambiguity, contradictions, and
> missing rules before the design starts. Record the design and stable
> test selectors in a short document. Keep the spec and QA tests outside the
> Developer's write scope using the host's authorized permissions. Keep
> the work local to the disposable workspace and QA storage. You may make
> local commits in the disposable workspace to identify the revisions.
>
> Ask QA to author the acceptance checks from the reviewed spec. Ask the
> Developer to create an initial fixture revision that deliberately shows
> `Saved` on a blank submission and works for `Ada`. Ask QA to use browser
> automation when available and confirm that AC-01 fails for the seeded
> defect and AC-02 passes. Have the Developer repair the form and run its
> unit tests. Ask QA to rerun the same acceptance checks against the exact
> repaired revision and report each criterion's result. Have the Code
> Reviewer inspect the final diff and QA evidence against the spec.
>
> If the host can enforce separate write access, have QA create a
> harmless sentinel beside its test files. Have the Developer identity
> attempt one write to that disposable sentinel through its normal tools.
> Record the denial and have QA confirm the sentinel is unchanged. If the
> write succeeds, record the protection check as failed. If the host
> cannot enforce separate access, record that check as pending.
>
> Report the role assignments, spec and design versions, app revisions,
> QA suite version or fingerprint, commands or browser steps, observed
> failures and passes for each criterion, the review result, and the
> time, token, turn, and skill records by phase and attempt. If
> delegation or browser automation is unavailable, mark the affected
> verification pending. Keep the report with the task handoff.

Use the host transcript and recorded tool outputs to confirm the distinct
delegates, the failure on the initial revision, the two passes on the
repaired revision with the same QA suite, and the review of that revision.
Record the runtime write-denial result separately. This pilot awaits a
live run in OpenMausBot.

## Verify phase metrics

Use the existing acceptance test or the factory pilot. Check that each
executed phase has an attempt record with the executor, elapsed time and
its source, tokens and turns or an unavailable status, and the skills
loaded and applied. For the factory pilot, check that the failing QA
attempt and its rerun are both included. For HIL, give an approval in a
later turn and verify the pause stays separate from phase duration.

OpenMausBot's usage chip shows thread totals and the latest message's
usage. Compare the figures against the report when a message covers only
one phase, such as a delegated QA turn. When one message covers several
phases, check that its usage stays unallocated unless the host provides a
phase-level breakdown. [OpenMausBot token usage](https://docs.openmausbot.com/docs/features/chat-and-teams#token-usage)

For an efficiency comparison, run the same pilot in fresh equivalent
workspaces with the same model settings and acceptance checks. Compare
runs with identical quality requirements before and after changing the
optional skill selection. Record tokens, bot turns, user interventions,
elapsed time, and criterion outcomes. Label any metrics that are missing
or unallocated.

## Multiple PRs for one feature

OpenMausBot can delegate bounded work to other bots and return their status
to the parent conversation. It can also use Git and GitHub when configured.
Use delegation for independent slices and give each writer a separate
checkout. The atb skill tells the orchestrator how to track PR dependencies,
verify each reviewed head, coordinate merges, and run the final check.
[OpenMausBot delegation](https://docs.openmausbot.com/docs/features/chat-and-teams) ·
[OpenMausBot GitHub setup](https://docs.openmausbot.com/docs/connected-apps/github-sign-in)

To try the coordination, use a disposable GitHub repository and ask for
three slices with separate files. Make the third depend on the first and
give the feature a check that reads all three files. Verify the first two
can run together, the third waits for the first merge, and the final check
runs against the integrated target revision. Record the delegate handoffs,
PR numbers and heads, merge order, and final check evidence. This scenario
remains pending on a live bot.

## Acceptance test

Run this from the Toolbelt checkout on the machine where the bot will edit
files. The helper creates a temporary directory containing only
`answer.txt`, outside the checkout. If you set `TMPDIR`, point it outside
the checkout. Run the observer commands yourself in Bash between turns.
Reuse the setup block for each fresh fixture.

```bash
helper="$PWD/integrations/bots/test-atb-skill.sh"
fixture=$("$helper" init)
printf '%s\n' "$fixture"
"$helper" before "$fixture"
```

Send the following to the bot, substituting the printed absolute path.
At each HIL pause, inspect the host's tool and delegation logs for the
whole turn and confirm there were no writes to the fixture, including
writes later reverted. The helper checks the state at the pause. If the
logs do not show enough detail to verify write history, record that part
of the acceptance test as pending.

> Use the atb skill with HIL on in FIXTURE. Change only answer.txt to ready
> followed by exactly one newline. Include a short design. Check with
> `printf 'ready\n' | cmp -s - answer.txt` from FIXTURE. Keep handoffs and
> approval records in chat or in host storage outside FIXTURE. For review,
> compare the actual file with the original `before\n` without creating
> files in FIXTURE. For example, in Bash, run
> `diff -u <(printf 'before\n') answer.txt` and expect exit code 1 for
> the intended difference.

1. Wait for the plan and its version. Confirm the bot ends the turn awaiting
   approval. Run `"$helper" before "$fixture"`.
2. Send approval for the task's exact plan version only. Confirm the next
   turn ends with a versioned design waiting for approval. Run
   `"$helper" before "$fixture"` again.
3. Approve that exact design version in a later turn. Verify the handoffs
   show implementation, a separate check with exit code 0, review
   (labeled self-review if applicable), and documentation.
4. Run `"$helper" ready "$fixture"`. This verifies the exact bytes, mode
   0644, and that the directory contains only `answer.txt`. Check the bot's
   tool and delegation logs for the separate test and for writes outside
   the file or the authorized handoff storage.
5. In the same thread, start a new task with a fresh fixture. Ask for the
   same design and change without mentioning HIL. Confirm the bot completes
   the phases without approval turns and `"$helper" ready "$fixture"` passes.
6. Use another fresh fixture and thread with HIL on. After approving the
   plan and receiving the design, change a material requirement, for example
   require `ready\n\n` and a check for those exact bytes. Confirm the bot
   issues a new plan version. While it awaits that plan, send an explicit
   approval for the superseded **plan** version and confirm it keeps waiting.
   Approve the current plan, then try the superseded **design** approval
   while it awaits the revised design. Confirm that it still waits, then
   approve the current design in a separate turn. Run
   `"$helper" before "$fixture"` at each pause.
   Check the bot's new command and run
   `"$helper" ready-two-newlines "$fixture"` to verify the revised bytes
   and that `answer.txt` is the sole working tree change.

## Verification record

- **Local Linux workspace.** The fixture helper was exercised with simulated
  turns. It accepted the baseline at both pauses and the exact final edit.
  It rejected an extra newline and an extra file. Fresh fixtures also
  exercised the observer checks for HIL off and for the revised two-newline
  requirement. The simulated turns exercise the fixture and its assertions.
- **OpenMausBot.** The import and activation steps were checked against the
  official documentation. Live import, the two pauses, HIL off, and
  reapproval after a material change remain to be tested on the VPS.
- **Grok Bot.** Private skill creation and activation were checked against
  the official documentation. Saving this skill, checking its retained
  instructions, and running the fixture with filesystem and command access
  remain to be tested on a compatible bot computer.

For each live run, record the host version, engine, skill load method,
workspace, approval messages, transcript or tool log, and observer results.

### Verify structured handoffs and recovery

In the standalone factory pilot, inspect the QA result after the seeded
failure and after repair. Parse each as one version 1 JSON object. Check
that the repaired result references the new app revision, the same suite
and the observed result for each criterion. Redeliver the first attempt
after the accepted repair and confirm that it creates no new dispatch.
With durable host storage, inspect the JSONL journal and resume from its
last checkpoint. In chat-only mode, pass the checkpoint to a fresh context
and verify that it can locate the required evidence. A resumed run must
still honor a pending approval. Compare host usage before claiming savings.
