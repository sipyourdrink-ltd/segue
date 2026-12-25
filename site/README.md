# Segue product page

A static introduction to the existing Claude Code and Codex integrations.
It adds no plugin behavior, release or package.

## Build and preview

From a Git checkout, with Python 3:

```sh
python3 site/build.py --output /tmp/segue-site
python3 -m http.server --directory /tmp/segue-site 8000
```

The build uses only local files. Both plugin manifests must have the same
version. Source links and the offline example point to the checkout's full
commit; `build.json` records it. `CONTENT_DATE` records the most recent content
review rather than the time of every rebuild.

The page's two offline checks already exist in `codex/segue.test.mjs`.
They use a synthetic transcript and a local stub, never a model account.
The page does not claim a fresh native-client installation test.

## Design and deployment

The layout reuses the studio's public Coactivity page styles. Segue's green
fills come from this repository's approved public
`assets/brand/header-light.svg`; neutral dark-mode link colors retain contrast.
No downloaded fonts, analytics or application JavaScript are used.

`.github/workflows/pages.yml` builds pull requests and deploys only from
`main` through the `github-pages` environment. GitHub Pages must be configured
for GitHub Actions. Existing required repository checks and independent review
still apply before merge. No custom domain or secret is needed.

When claims or behavior change, review the copy, re-run the documented checks,
and update the content date. Do not use this page as evidence of a new release,
model quality, model pricing or native-client hook invocation.
