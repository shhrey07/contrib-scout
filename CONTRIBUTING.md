# Contributing

Thanks for helping improve Contrib Scout. Keep changes focused and include a regression test for behavior changes.

## Development

- Runtime code uses only the Python standard library.
- Keep tests offline and deterministic by using a fake GitHub API client.
- Do not add code that writes to GitHub. This tool is intentionally read-only.
- Do not print or store `GITHUB_TOKEN` values.

Run the suite with:

```bash
python -m unittest discover -s tests -v
```

## Pull requests

Describe the user-facing problem, the change, and the tests you ran. Please check existing issues and pull requests before starting substantial work.
