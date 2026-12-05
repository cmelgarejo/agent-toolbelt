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
