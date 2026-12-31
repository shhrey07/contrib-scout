# Contrib Scout

**Find a good issue. Check for duplicate work. Read the repo rules first.**

Contrib Scout is a read-only CLI for open-source contributors. It uses GitHub's public REST API to rank open issues, find open pull requests that may already cover them, and highlight contribution rules from common `AGENTS.md` and `CONTRIBUTING.md` files.

It does not open, comment on, close, or modify GitHub issues or pull requests.

## Why

An issue labeled `good first issue` can still be assigned, blocked on maintainer approval, or already covered by a pull request. Contrib Scout puts those checks in one small report and links each signal back to its evidence.

## Install

Requires Python 3.10 or later. Runtime dependencies: none.

```bash
python -m pip install .
```

Or run the module directly:

```bash
python contrib_scout.py google/adk-python
```

## Use

```bash
contrib-scout google/adk-python
contrib-scout stanfordnlp/dspy --limit 50 --format json
```

Public requests work without a token. For higher GitHub API rate limits, set a personal access token in the environment. Contrib Scout only sends it to `api.github.com` for read-only requests.

```bash
export GITHUB_TOKEN="github_pat_..."
contrib-scout owner/repository
```

## What the report means

- Good-first-issue and help-wanted labels raise the score.
- Bug and actionable labels add evidence.
- `needs-triage`, `for-maintainers`, and locked issues are surfaced as **HOLD** signals.
- Assigned issues are marked so you can check with the assignee before starting.
- Open PR references and strong title overlap are listed as possible duplicates. They are heuristic matches and require a human check.
- Common contribution-policy files are scanned for phrases about asking maintainers first, AI submission restrictions, and human review.
- No detected policy phrase is **not** permission to contribute. Read the linked policy and issue discussion yourself.

The score is a sorting hint, not an approval or quality judgment. An issue can have missing, stale, or misleading labels. Always verify current issue state, assignments, open PRs, contribution instructions, and maintainer expectations before acting.

## Scope and privacy

Contrib Scout makes GET requests to GitHub's public REST API. It does not use an AI service, collect profile data, store credentials, or send write requests. It scans at most 500 issues and 100 open PRs per repository per run. Unauthenticated GitHub requests have a lower rate limit.

## Development

```bash
python -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](LICENSE).
