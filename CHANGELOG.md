# Changelog

Versions before 0.13.0 are described on the [releases page](https://github.com/sipyourdrink-ltd/segue/releases).

## 0.13.0

### What to do when updating from 0.12

- Claude Code: `claude plugin marketplace update sipyourdrink`, then `claude plugin update segue@sipyourdrink`, then start a new session. You need Claude Code 2.1.287 or later (was 2.1.278).
- Codex: run `git pull` in the clone, then `codex plugin add segue@sipyourdrink` again. The hooks changed (`SessionStart` replaces `PostCompact`, `PreToolUse` is gone), so trust them again in `/hooks`. Hooks wired by hand have to be replaced in `~/.codex/hooks.json`; the [README](README.md#codex-cli-and-the-chatgpt-desktop-app) says how.
- `CLAUDE_CODE_ENABLE_FUNCTION_HOOKS` is no longer needed.

### Added

- **Your messages come back word for word after every compaction.** Each prompt is recorded when it is sent, also one typed while the agent is working, and so is each answer in a question dialog. A short "yes" is kept with what it answered. From Claude Code 2.1.333 on the record is kept with the conversation, so a resume, a fork and a rewind carry it along. The context gets up to 16,000 characters and the card up to 200,000. What had to be cut is marked, with the card where it stands whole, if one has it. What no card or transcript has, and the record has no room for, goes into a file beside the cards. Before, one message was put back, and a rule said earlier depended on the summary.
- **The sections of the previous card are given to the next summary**, up to 16,000 characters of them, so an open part of the plan, a result or a limit does not depend on the summary in between.
- **A Results section in the card**: what the work found out, given whole rather than as a count.
- **The task list in the card** now also comes from this session's files of the Task tools and from the desktop app's plan tool. Before, it came from `TodoWrite`.
- **Codex**: the card is named at session start after a compaction and on resume. Your messages are in it, up to 200,000 characters, secrets are masked, and it is written in one piece with mode 0600.
- **A benchmark** in [`bench/`](bench/): seeded scenarios, checks on the files a run leaves, no judging model.

### Changed

- A compaction can make a second, short call to the small model, which checks the reply. Measured with Haiku, it costs about a tenth of a cent at most and takes one to two seconds.
- After a manual `/compact` the agent is told that your next message comes first. After an automatic one it is told to carry on.
- A compaction no longer waits for running subagents, in Claude Code or in Codex. Claude Code keeps them and Workflow runs going through a compaction, and they report back; the card lists those that have not ended.
- A speculative compaction is no longer summarised: its card could be out of date by the time the real one ran.
- In the transcript the summary model reads, tool output is marked as such, cannot close its block or pose as you, and is shown with its beginning and its end.
- The whole card is masked now, the model's sections too. segue's patterns also cover private keys, GitLab tokens, passwords in URLs and names such as `PGPASSWORD`; Claude Code's own detector runs before them where there is one. After a name that ends in `token`, `api_key` or `access_key`, a value is masked if it has at least six characters and either a digit or a length of 16. Other values there are left as they are, also ones that 0.12.1 masked.
- A card is a new file every time: two compactions in one second no longer overwrite each other.
- The reply of the summary model may take 16,000 tokens instead of 8,000, so a long card is not cut off.

### Fixed

- A reply is checked before it replaces the conversation. Where it lacks the summary or the card, or the check turns one of them down as a refusal or a request for the conversation, the built-in summary runs; the [README](README.md#how-it-works) says how often the check errs. 0.12.1 took every untagged reply of 200 characters or more as the summary.
- A call of Claude Code that never comes back no longer holds up a compaction for good: segue goes on without it. One such call costs about 30 seconds at most on a compaction, and about five and a half on a prompt.
- A reply that goes on to the card without closing `</summary>` no longer swallows it. In 0.12.1 the card of such a reply had no plan.
- Text of another session, a scheduled prompt, a skill or the application is no longer put back as your request. A message that the host does not vouch for is kept with a note.
- The session-start script runs Python with `-I`. Before, it could import a module from the project folder, so a repository could have run code when a session with a finished Workflow run was resumed or compacted there.
- A card pointer shipped inside a repository is no longer printed into the context.
- With `CLAUDE_CONFIG_DIR` set, the list of the Task tools and the Workflow runs are read from there. Before, they were not found.
- Codex: a session whose transcript had grown past half a gigabyte got no card at any later compaction, and you were not told. The transcript is read in parts now, and a line too long to be read is left out and noted on the card. A compaction that ends without a card says so.
- Codex: after a compaction that got no card, an older card was named as if it had just been written. Now segue says that the last compaction got none, or that the card may be from an earlier one.

### Removed

- The options `holdForAgentsMinutes` and `agentGuardPercent`, and for Codex `SEGUE_HOLD_MINUTES` and `SEGUE_GUARD_PERCENT`, and with them the refusal of a new subagent when the context is nearly full. A value left in your settings is ignored.
- The project files `.claude/handoff-current.md` and `handoff-<session>.md`, the `.summary.md` copy beside a card, the index `cards.jsonl` and the PreCompact shell hook: where the module does not load, nothing is added to the compaction any more. The list of Workflow runs is still printed after a compaction or a resume. Such files from earlier versions are neither read nor deleted, and you can delete them. In Claude Code, cards of earlier versions are read as before.
