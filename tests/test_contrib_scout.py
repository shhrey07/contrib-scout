import unittest

from contrib_scout import (
    Candidate,
    GitHubApi,
    PolicySignal,
    ScanResult,
    ScoutError,
    _policy_signals,
    _possible_prs,
    _rank,
    render_markdown,
    scan_repository,
)


class FakeApi(GitHubApi):
    def __init__(self):
        super().__init__()
        self.file_reads = []

    def list_all(self, path, limit):
        if path.endswith("/issues"):
            return [
                {
                    "number": 9,
                    "title": "Document supported Python versions",
                    "html_url": "https://github.com/acme/tool/issues/9",
                    "labels": [{"name": "good first issue"}],
                },
                {
                    "number": 8,
                    "title": "Bug: cache misses after refresh",
                    "html_url": "https://github.com/acme/tool/issues/8",
                    "labels": [{"name": "bug"}, {"name": "needs-triage"}],
                    "assignees": [{"login": "maintainer"}],
                    "locked": True,
                },
                {
                    "number": 7,
                    "title": "Already a pull request",
                    "html_url": "https://github.com/acme/tool/pull/7",
                    "pull_request": {
                        "url": "https://api.github.com/repos/acme/tool/pulls/7"
                    },
                    "labels": [],
                },
            ]
        if path.endswith("/pulls"):
            return [
                {
                    "number": 12,
                    "title": "Document supported Python versions",
                    "body": "Closes #9",
                    "html_url": "https://github.com/acme/tool/pull/12",
                }
            ]
        raise AssertionError(f"Unexpected endpoint: {path}")

    def read_repo_file(self, repo, path):
        self.file_reads.append(path)
        if path == "AGENTS.md":
            return "## Agent rules\n\nDo NOT run git push or create a PR on behalf of the user."
        if path == "CONTRIBUTING.md":
            return (
                "For issues without help wanted, ask a maintainer before contributing."
            )
        return None


class ContribScoutTests(unittest.TestCase):
    def test_rejects_invalid_repository_names(self):
        with self.assertRaisesRegex(ScoutError, "owner/name"):
            scan_repository(FakeApi(), "https://github.com/acme/tool")

    def test_ranks_labels_and_marks_holds(self):
        score, reasons, hold = _rank(
            {"labels": [{"name": "good first issue"}, {"name": "bug"}]}, []
        )
        self.assertEqual(score, 8)
        self.assertFalse(hold)
        self.assertIn("is labeled as a bug", reasons)

        score, reasons, hold = _rank({"labels": [{"name": "needs-triage"}]}, [])
        self.assertTrue(hold)
        self.assertEqual(score, 0)
        self.assertIn("triage or maintainer hold", reasons[0])

    def test_detects_issue_references_and_title_overlap(self):
        issue = {
            "number": 9,
            "title": "Document supported Python versions",
            "html_url": "https://github.com/acme/tool/issues/9",
        }
        pulls = [
            {
                "title": "Docs: supported Python versions",
                "body": "Closes #9",
                "html_url": "https://github.com/acme/tool/pull/12",
            },
            {
                "title": "Unrelated refactor",
                "body": "No relation",
                "html_url": "https://github.com/acme/tool/pull/13",
            },
        ]
        matches = _possible_prs(issue, pulls)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["url"], "https://github.com/acme/tool/pull/12")

    def test_extracts_policy_signals_with_source_excerpt(self):
        signals = _policy_signals(
            {
                "CONTRIBUTING.md": "For issues without help wanted, ask a maintainer before contributing."
            }
        )
        self.assertTrue(
            any(signal.kind == "ask_maintainer_first" for signal in signals)
        )
        self.assertEqual(signals[0].source, "CONTRIBUTING.md")

    def test_scan_filters_prs_and_surfaces_duplicate_and_policy(self):
        api = FakeApi()
        result = scan_repository(api, "acme/tool", limit=20)
        self.assertEqual([issue.number for issue in result.candidates], [9, 8])
        self.assertEqual(result.open_pr_count, 1)
        self.assertTrue(result.candidates[0].possible_prs)
        self.assertTrue(result.candidates[1].triage_hold)
        self.assertEqual(result.candidates[1].assigned_to, ["maintainer"])
        self.assertTrue(result.candidates[1].locked)
        self.assertIn("AGENTS.md", result.policy_files)
        self.assertIn("CONTRIBUTING.md", result.policy_files)
        self.assertTrue(
            any(
                signal.kind == "ask_maintainer_first"
                for signal in result.policy_signals
            )
        )
        self.assertTrue(
            any(
                signal.kind == "submission_restriction"
                for signal in result.policy_signals
            )
        )

    def test_markdown_escapes_repository_text_and_rejects_external_links(self):
        result = ScanResult(
            repository="acme/tool",
            candidates=[
                Candidate(
                    number=1,
                    title="[unsafe](javascript:alert(1))",
                    url="javascript:alert(1)",
                    labels=["*bug*"],
                    assigned_to=[],
                    locked=False,
                    score=0,
                    reasons=["text with `markdown`"],
                    triage_hold=False,
                    possible_prs=[],
                )
            ],
            policy_files=["AGENTS.md"],
            policy_signals=[
                PolicySignal("submission_restriction", "AGENTS.md", "Do NOT open a PR.")
            ],
            open_pr_count=0,
        )
        rendered = render_markdown(result)
        self.assertNotIn("](javascript:", rendered)
        self.assertIn(r"\[unsafe\]", rendered)
        self.assertIn(r"\*bug\*", rendered)


if __name__ == "__main__":
    unittest.main()
