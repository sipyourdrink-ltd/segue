# Changelog

Versions before 0.13.0 are described on the [releases page](https://github.com/sipyourdrink-ltd/segue/releases).

## 0.13.0

### Added

- **Your messages come back word for word after every compaction.** Each prompt is recorded when it is sent, also one typed while the agent is working, and so is each answer in a question dialog. From Claude Code 2.1.333 on the record is kept with the conversation, so a resume, a fork and a rewind carry it along. The context gets up to 16,000 characters and the card up to 200,000; what had to be cut is marked, with the card where it stands whole, if one has it. What neither a card nor the transcript has, and the record has no room for, goes into a file beside the cards, so that a new process still has it. Before, one message was put back, and a rule said earlier depended on the summary.
- **The sections of the previous card are given to the next summary**, up to 16,000 characters of them, so an open part of the plan, a result or a limit does not depend on the summary in between.
- **A Results section in the card**: what the work found out, given whole rather than as a count.
- **The task list in the card** now also comes from this session's files of the Task tools and from the desktop app's plan tool. Before, it came from `TodoWrite`.
- **Codex**: the card is named at session start after a compaction and on resume, your messages are in it, up to 200,000 characters, secrets are masked, and it is written in one piece with mode 0600.
- **A benchmark** in [`bench/`](bench/): seeded scenarios, five arms, checks on files instead of a judging model.

### Changed

- Needs Claude Code 2.1.287 or later (was 2.1.278). `CLAUDE_CODE_ENABLE_FUNCTION_HOOKS` is no longer needed.
- After a manual `/compact` the agent is told that your next message comes first. After an automatic one it is told to carry on.
- A compaction no longer waits for running subagents. Claude Code keeps them and Workflow runs going through a compaction, and they report back; the card lists those that have not ended. Codex no longer holds a compaction for them either. Its hooks changed (`SessionStart` replaces `PostCompact`, `PreToolUse` is gone), so trust them again in `/hooks`. Hooks wired by hand have to be replaced in `~/.codex/hooks.json`; the README says how.
- A speculative compaction is no longer summarised: its card could be out of date by the time the real one ran.
- In the transcript the summary model reads, tool output is marked as such, cannot close its block or pose as you, and is shown with its beginning and its end.
- Secrets in the card are masked by Claude Code's own detector where there is one, then by segue's patterns, which now also cover private keys, passwords in URLs, and the values of names that end in `token`, `api_key` or `access_key`: those of six characters or more that have a digit, and those of 16 or more. A short value of letters only is left as it is.
- A card is a new file every time: two compactions in one second no longer overwrite each other.
- The reply of the summary model may take 16,000 tokens instead of 8,000, so a long card is not cut off.

### Fixed

- A reply is checked before it replaces the conversation. Where it lacks the summary or the card, or one of them does not show that it knows the conversation, as a refusal does not, the built-in summary runs; the README says how often the check errs. 0.12.1 took every untagged reply of 200 characters or more as the summary.
- A call of Claude Code that never comes back no longer holds up a prompt or a compaction for good: segue goes on without it, after about five and a half seconds for a prompt and about 30 for a compaction.
- Where Claude Code is late to say which session it is, or runs another one by the time a message is recorded, what one session was asked can no longer get into the record of another.
- A reply that goes on to the card without closing `</summary>` no longer swallows it. In 0.12.1 this was the usual reason for a card without a plan.
- Text of another session, a scheduled prompt, a skill or the application is no longer put back as your request. A message that the host does not vouch for is kept with a note.
- The session-start script runs Python with `-I`. Before, it could import a module from the project folder, so a repository could have run code when a session with a finished Workflow run was resumed or compacted there.
- A card pointer shipped inside a repository is no longer printed into the context.
- With `CLAUDE_CONFIG_DIR` set, the list of the Task tools and the Workflow runs are read from there. Before, they were not found.
- Codex: a session whose transcript had grown past half a gigabyte got no card at any later compaction, and nothing said so. The transcript is read in parts now, and a line too long to be read is left out and noted on the card. A compaction that ends without a card says so.
- Codex: where two compactions began in the same millisecond, the one without a card is no longer said to be the last.

### Removed

- The options `holdForAgentsMinutes` and `agentGuardPercent`, and for Codex `SEGUE_HOLD_MINUTES` and `SEGUE_GUARD_PERCENT`, and with them the refusal of a new subagent when the context is nearly full. A value left in your settings is ignored.
- The project files `.claude/handoff-current.md` and `handoff-<session>.md`, the `.summary.md` copy beside a card, the index `cards.jsonl` and the PreCompact shell hook: where the module does not load, nothing is added to the compaction any more. Such files from earlier versions are neither read nor deleted. In Claude Code, cards of earlier versions are read as before.
