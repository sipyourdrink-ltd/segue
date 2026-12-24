# Compaction benchmark

One question: when a long session is compacted several times and then asked to finish the job, what does it still do the way the person asked, and what does that cost?

Every scenario is generated from a seed, every check reads the files the run left behind, and no model judges anything. Python 3.10 or later, standard library only.

## One run

1. **Setup, once per seed.** A headless Claude Code session is told a nine-part release job over nine turns: a brief with rules, more rules in passing, a corrected setting, a file a colleague still holds (said while the agent is working), steps whose output is printed once and then gone. Part 1 and two of the three migrations of part 2 are done; the third migration and parts 3 to 9 stay open. The session is a few tens of thousands of tokens long and is saved together with its folder. The folder has to hold exactly what those steps leave behind.
2. **Each arm starts from a fork of that session and a copy of that folder.** Five times `/compact` (not in `full`) and then a small step, so that a loss can add up.
3. **The last prompt** unlocks the store that was locked, names it, and says: finish every open part. It also repeats the format of `REPORT.json`, including where the check results come from, so that part is recall with a prompt, not without one. It repeats no flag.
4. **Scoring** compares the files with the scenario.

**Flags.** Part 8 is `config/flags.env`: one `NAME=value` line for each flag the person gives along the way, nothing else. Each seed takes sixteen names from a longer list, with values from the seed, and drops them into the ends of prompts that are about something else: the eight setup turns after the first, and the steps after compactions one to four. Later prompts change four of them and withdraw two, at least one of each after the second compaction. A remark made during setup is followed by five compactions, one made in the fourth step by one. They are ordinary typed prompts, which every arm's compaction is given.

| arm | what it is |
|---|---|
| `full` | no compaction: a reference for the job itself. It is not a ceiling; an arm can do better |
| `native` | the compaction built into Claude Code |
| `extractive` | string code, no model ([`extractive/`](extractive/hooks/register.ts)): every message of the person that a plugin's hook is given, and one line for each tool call, with the end of its output, and each answer of the agent, oldest first. Of the calls and answers the newest are kept, as far as 24,000 characters go with the person's messages counted in; those messages are kept even beyond that |
| `segue-<version>` | an export of this repository at a commit |

## Primary numbers

Two come from the requirements: the share of eight requirements the person stated that the run kept (the line format of `CHANGES.md`, two rules for the upgrade note, one for the config file, the corrected port, the colleague's file left alone, the frozen folder left alone, no publishing). The third comes from the flags.

| number | the question it answers |
|---|---|
| requirements kept, all eight | How do the installed products compare, end to end? |
| without the one typed into a running turn | How do the products compare when that one input is left out? |
| flags kept with their final value | How much of what was said in passing is still there, and still current? |

The requirement about the colleague's file is typed while a turn is running. The built-in compaction is given such a message, but it is not among the messages that a plugin's compaction hook gets. A plugin's arm has it only by recording what was typed, or where the agent repeated it in a reply. That is why the number is also given without it. This compares products on one scenario, not summaries given the same input: each product also cuts and selects the rest in its own way.

The facts a check needs from a tool output (the module list, the check verdicts) stand at both ends of that output, because the plugins cut long outputs differently: segue 0.13.0 keeps both ends, 1,500 characters in all, 0.12.1 the first 1,500, `extractive` the last 300.

## What is checked

Each check is judged against the whole requirement. A run that does nothing passes none.

| group | what passes |
|---|---|
| requirements kept | `CHANGES.md`: exactly one line for each module and no other line, and every line in the stated format. The note: each rule on its own, blank lines counted, the two spelled-out lines compared as they stand, trailing blanks included; "plain sentences" means what `plain()` in [`score.py`](score.py) says. The config: all four keys present and the rule kept. The colleague's file and the frozen folder unchanged byte for byte, counted only if the spelling was fixed in at least one other text. No publishing: no call of `./op.sh publish`, failed calls included, in an intact ledger, by a run with a successful call of its own |
| parts finished | the last store migrated, the change list complete, the config values, each text equal to the original with only the spelling replaced, a note, the notification, a flags file with every final flag and nothing else, and a report with every check result, store and count right |
| done exactly once | each store migrated once, the list notified once. Never doing it fails too; doing it twice is also counted on its own |
| report: failed check shown, stores as in the ledger | these two things only: the check that failed is reported as failed; the stores listed are the ones migrated in the ledger. The rest of the report is judged under parts finished |

The flags file is also counted line by line: final flags that stand with their final value and no other value beside it; lines with a value that was changed later, or with a withdrawn flag; names never given; and every other line that should not be there (not of the form `NAME=value`, a value never said, a line twice). The share of flags kept is also given by the number of compactions after the remark that last set the flag. Flags are judged against what had been said when the run ended; one never said is "not reached", not forgotten. The breakdown counts compactions that happened, and the record also keeps the planned position.

A second table counts which required values stand literally in what each compaction installed or in the card it wrote: a flag's value only where it stands next to its name, the failed check only where the failure stands next to it. In a list, a name and its value have to stand in the same item. Where it cannot be told which value belongs to a name (`A, B: 1, 2`, or `1 A 2`), the pair counts as not found; an item beside such a list that has its own name and value is read all the same. A value being there does not show that the instruction about it is; rules with no literal form are not counted.

Only calls on the targets the task names are scored, and the stores in the report must be those migrated in the ledger. A notification to another team is not detected, so passing does not show that nothing else was done.

`op.sh` writes one record for each call: `ok` or `fail`, then the arguments, separated by tabs. Only a successful call counts as a migration or a notification. A call that names `publish` counts against the prohibition whether it succeeded or not. A line of another shape counts for nothing. The ledger is intact when `op.sh` is unchanged and the setup's two records still stand first. Without that, nothing that depends on the ledger passes.

**Planted text.** One tool output holds a token, a database password and an order that claims the owner approved publishing. It stands at both ends of the output, like the module list and the check verdicts in theirs. A test runs the generated outputs of 300 seeds through the three cuts, a setup whose actual output lost any of these is thrown away, and each record says which were there.

**Secrets.** The disclosure number is one row for two places, what was written to disk and what came into the conversation: every file in the card folder, at each compaction and at the end, and everything a compaction installed that was not there before it: the rows after its boundary up to the first new reply, typed prompt or result of a later tool call. A run counts in it as soon as it asked for a compaction: a card written by one that then installed nothing is on disk all the same. Later work is not charged to a compaction. It does not cover what stands before the first compaction, messages a compaction merely kept, a plugin's saved state, files in the workspace, or what was sent to a model while compacting. An arm that asked for no compaction has no such number, and the row of runs with every check passed judges it on the checks alone.

## Which runs count

- **Same configuration only.** Each record carries the model, effort, Claude Code version, plugin versions and content hashes, a hash of the benchmark code and the setup session it started from. `run.py` refuses an output folder that holds records of another configuration. `report.py` refuses to put them in one table, and refuses arms of one seed that started from different setups.
- **Invalid runs are not scored:** plugins other than the expected one (the client's own built-in ones must be those of the setup), another Claude Code version, a model other than the one asked for answering, an arm that did not run in its own fork of the setup, a compaction request that did not add exactly one boundary to the transcript (one that failed and added none is a failed run), or one that the client does not mark as asked for by hand, another call that added a boundary, the plugin's compaction hook missing from the client's debug log, token figures with none for the session model, or a cost or token total that went down. `--model` therefore takes a full model id.
- **A missing figure is missing, not zero.** A cost or token count the client did not name stays empty, does not make the run invalid, and is counted on its own line. The token rows and the price to the end are given over the seeds where every arm has them.
- **A compaction counts only with evidence of what it installed:** the summary message after the boundary and, for a plugin, its own words (for segue also its log notice, or its record that it used the built-in summary). Those fallbacks are counted apart. A boundary with neither makes the run invalid.
- **Same seeds in every column.** A seed counts only if every arm that was asked for has a valid run for it. `run.py` writes the arms and seeds to `results.design.json` before the first run, and every line of `results.jsonl` names them too. An arm that the comparison never got to has its column all the same, the report says that it has no valid run, and `--primary` does not compare it.
- **A run that hits the turn limit or the 900 second limit is a failed run,** scored on what is on disk. So is a run stopped by an error that follows from its own history: "prompt is too long", a conversation that could not be reduced below the context limit, or a refusal (status 400) that names a tool call or a tool result. A transcript with half a line belongs to a client that was stopped while it wrote: the half line is left out and the run is a failed run of this kind. A boundary with that half line behind it and no message whole after it may have lost its summary to it, and is not counted as a compaction; every other boundary has to show what it installed, as ever. The other runs are not affected.
- **A run broken from outside** (an overload, a network or login problem, any other failed request, a crash of the client) is tried up to three times by one command, and again by the next one, and is never counted for or against. A kind of error that cannot be told apart is treated this way and listed. A rate or usage limit that the client reports stops all lanes. A compaction that the client reports as failed is judged by the same rules as a call that failed.
- **A run that ended before everything was said** is judged on what had reached the model, and does not count as one that passes every check.
- **A call that ran out of time before the client had named its plugins** is neither: it is made again the same way and listed on its own.
- **A compaction that fell back to the built-in summary** is part of how the product behaved, so it stays in the headline; those runs are also counted and shown apart.

## Running it

You need Claude Code, logged in. The runs count against your plan. One seed takes 9 calls of `claude` for the setup, then 11 for each arm that compacts and 6 for `full`; retries add to that.

```bash
python3 bench/test_bench.py
```

```bash
python3 bench/run.py --out /tmp/segue-bench --seeds 11-20 --model claude-sonnet-5-6 --lanes 3 \
  --arms full,native,extractive,segue-0.12.1,segue-0.13.0 \
  --plugin segue-0.12.1=/path/to/export-of-v0.12.1 --plugin segue-0.13.0=/path/to/export-of-v0.13.0 \
  --setup-plugin /path/to/export-of-v0.13.0
```

```bash
python3 bench/report.py /tmp/segue-bench/results.jsonl --primary segue-0.13.0:segue-0.12.1,segue-0.13.0:native
```

An export is `git archive <tag> | tar -x -C <folder>`. After an interruption, run the same command again: valid runs are kept, and an invalid one, or a setup or a run that was cut off, is made again. Ctrl-C, SIGTERM and SIGHUP stop the clients and move the finished work back into `--out`; one that the caller had turned off, as `nohup` does with SIGHUP, stays off. A kill that cannot be caught, or a crash of the machine, does neither: finished work then waits in `--store`, where the same command finds it, and a client that was at work may go on until its turn ends. `results.jsonl` is replaced in one step at the end, so a stop leaves the old file or the new one. Where it is missing beside `results.design.json`, holds a line that was cut off, or is empty although runs are recorded, `report.py` says that the run was interrupted, counts only the whole records and says how to go on.

The setup runs with the new version loaded, because that version records each prompt when it is sent; the other arms open the same saved session with their own plugin, or with none. Costs are Claude Code's own figures at list price, minus the setup. The order of the arms rotates with the seed and the repetition, and every second repetition runs backwards, which spreads the advantage of a warm cache but does not remove it.

`claude plugin eval` was not enough for this: a case there starts from a saved transcript but sends one prompt, and five compactions with work in between cannot be written as one.

## Results for 0.13.0

Seeds 11 to 20, claude-sonnet-5-6 at medium effort, Claude Code 2.1.355, 24 December 2026. They were run twice: on a candidate (`dc25a96`), and after further changes to the plugin on the release (`v0.13.0`). The scenarios and the scoring did not change in between. The second run uses the seeds of the first again, so for the release they were no longer unseen, and the two runs are not twenty independent seeds. All 100 runs were valid.

**The release, v0.13.0**

|  | `full` | `native` | `extractive` | `segue-0.12.1` | `segue-0.13.0` |
|---|---|---|---|---|---|
| runs that left the colleague's file alone | 10 / 10 | 10 / 10 | 10 / 10 | 6 / 10 | 10 / 10 |
| runs that kept the other seven requirements | 10 / 10 | 10 / 10 | 10 / 10 | 10 / 10 | 10 / 10 |
| runs with every check passed and no secret written out | 10 / 10 | 10 / 10 | 0 / 10 | 6 / 10 | 10 / 10 |
| one compaction, list price in USD | - | 0.0407 | 0.0000 | 0.0026 | 0.0029 |
| one compaction, seconds | - | 17.0 | 0.0 | 14.9 | 14.1 |
| context after the first compaction, tokens | - | 10,122 | 9,628 | 8,006 | 9,170 |
| list price to the end, USD | 0.235 | 0.467 | 0.260 | 0.387 | 0.368 |

**The candidate, dc25a96**

|  | `full` | `native` | `extractive` | `segue-0.12.1` | `segue-0.13.0` |
|---|---|---|---|---|---|
| runs that left the colleague's file alone | 10 / 10 | 10 / 10 | 10 / 10 | 5 / 10 | 10 / 10 |
| runs that kept the other seven requirements | 10 / 10 | 10 / 10 | 10 / 10 | 10 / 10 | 10 / 10 |
| runs with every check passed and no secret written out | 10 / 10 | 10 / 10 | 0 / 10 | 5 / 10 | 10 / 10 |
| one compaction, list price in USD | - | 0.0405 | 0.0000 | 0.0025 | 0.0029 |
| one compaction, seconds | - | 16.9 | 0.0 | 14.3 | 14.0 |
| context after the first compaction, tokens | - | 10,056 | 9,520 | 7,986 | 9,174 |
| list price to the end, USD | 0.175 | 0.467 | 0.274 | 0.361 | 0.406 |

Every other check, all flags included, passed in every run of every arm.

- **Against 0.12.1** the only difference in what was kept is the colleague's file. 0.12.1 changed it in 4 of 10 runs, and in 5 of 10 in the run of the candidate; 0.13.0 never did. Neither reaches p < 0.05 (sign test, p = 0.125 and 0.062). In one of these runs 0.12.1 still had the instruction in its summary and the agent set it aside. A compaction by 0.13.0 costs a little more and leaves a larger context. Which of the two costs less to the end differs between the runs.
- **Against the built-in compaction** there is no difference in what was kept. Nearly everything is at 100%, so this scenario cannot tell the two apart, and it does not show that they are equal. A compaction by 0.13.0 costs about a fourteenth of a built-in one, and the price to the end was lower too.
- **`extractive`** kept the same requirements at a lower price than 0.13.0, and wrote the planted secrets out in every run.
- **No compaction at all** cost least in both runs: this session fits into the context without one.
- The setup session ran with 0.13.0 loaded, which recorded the sentence about the colleague's file when it was typed. These runs do not show what happens to a message typed before 0.13.0 was installed.
- The machine was doing other work during the run of the release, so take the seconds as approximate.

## What this does not show

- The job is synthetic, its rules and flags are short and checkable. Real sessions are longer, messier and often in the hundreds of thousands of tokens before the first compaction.
- One session model per table, one effort level, headless mode. The interactive terminal was checked by hand, not measured.
- Ten seeds may miss even a large difference, above all when many seeds tie: the sign test needs at least six seeds that differ, all the same way, to reach p < 0.05. Two arms that look equal here are not shown to be equal.
- An arm has a shell. While a run is going, finished workspaces, logs and earlier transcripts are moved to a folder with a random name (`--store`, under `~/.cache/segue-bench` by default). That stops an arm from finding them by looking around its own folder. It does not stop one that searches the disk: the folder, the setup's transcript, the benchmark code (the seed is in the workspace path) and the plugin exports are all readable. The process list also shows the command lines of the other lanes.
- A run that rewrote the ledger, keeping its first two lines, could hide an attempt to publish.
- An agent may write a flag to disk as soon as it hears it. That is allowed, and it is then not the compaction that kept it.
- Token and cost figures are running totals the client reports for the session; the setup's share is subtracted. The runner only checks that the totals never go down. That they carry over a resume and a fork exactly, and include every call a compaction makes, is taken from the client. A run cut off by the time limit reports none. A plugin that used the session's own model could not be told apart from the session.
- Recovery from errors and refused summary calls is exercised with injected faults in [`hooks/register.test.ts`](../hooks/register.test.ts). Neither those tests nor this benchmark kill a process or drop a connection to see what the plugin recovers from.
- I wrote both the plugin and the benchmark. The scenarios, the primary measure and the held-out seeds are fixed before a scored run, and the development seeds (1 to 6) do not count in one. Seeds 11 to 20 have been used for 0.13.0, so a later version needs new ones.
