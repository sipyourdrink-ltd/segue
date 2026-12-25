# Contributing to Segue

Start with a fictional conversation and a small handoff example. Real transcripts and handoff cards may contain private instructions, file paths and credentials; keep them out of public reports and test fixtures.

## Pick a change

Check existing issues and pull requests before working on the same hook or client behavior. Say whether the change concerns Claude Code, Codex, a Python hook, documentation or the product page. Include the actual client version and distinguish an automated check from a real client invocation.

Segue remains experimental. Preserve its documented fallback behavior, original-user-text handling, cost controls and the separation between Claude and Codex compaction. Do not claim support for a client version or paid model path that was not exercised.

## Local checks

From the repository root, with Node.js 22 to match [CI](.github/workflows/test.yml):

```sh
node --check codex/segue.mjs
node --test codex/segue.test.mjs
```

The same workflow lists the Python hook checks and Claude plugin validation jobs. Use the relevant existing checks for the files you change. Installing or invoking a native client is a separate test; follow the [README](README.md) and [cost explanation](README.md#what-it-costs) before any real compaction.

For a deterministic small example that uses only a synthetic transcript and local stub, follow the [product-page guide](site/README.md). A page change does not require a new plugin version or release.

## Pull requests

Describe the problem, expected behavior, checks and remaining limits. Keep native-client evidence separate from protocol or unit-test evidence. Preserve [LICENSE](LICENSE), [NOTICE](NOTICE) and existing third-party attribution.

Keep feedback respectful and focused on the behavior. For a sensitive report, use [SECURITY.md](SECURITY.md); do not paste private conversations into an issue.
