"""Find contribution candidates with evidence from GitHub's public API."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

API_ROOT = "https://api.github.com"
POLICY_PATHS = ("AGENTS.md", "CONTRIBUTING.md", ".github/CONTRIBUTING.md")
GOOD_LABELS = {"good first issue", "good-first-issue", "help wanted", "help-wanted"}
BUG_LABELS = {"bug", "type: bug", "bug report"}
HOLD_LABELS = {"needs-triage", "needs triage", "for-maintainers"}


class ScoutError(Exception):
    """Raised when GitHub data cannot be read or parsed."""


@dataclass(frozen=True)
class PolicySignal:
    kind: str
    source: str
    excerpt: str


@dataclass(frozen=True)
class Candidate:
    number: int
    title: str
    url: str
    labels: list[str]
    assigned_to: list[str]
    locked: bool
    score: int
    reasons: list[str]
    triage_hold: bool
    possible_prs: list[dict[str, str]]


@dataclass(frozen=True)
class ScanResult:
    repository: str
    candidates: list[Candidate]
    policy_files: list[str]
    policy_signals: list[PolicySignal]
    open_pr_count: int


class GitHubApi:
    """Small read-only GitHub REST client using only the standard library."""

    def __init__(self, token: str | None = None, timeout: float = 20.0):
        self.token = token
        self.timeout = timeout

    def get(self, path: str) -> Any:
        request = Request(
            f"{API_ROOT}{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "contrib-scout/0.1",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code == 404:
                return None
            if error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0":
                reset = error.headers.get("X-RateLimit-Reset", "unknown")
                raise ScoutError(
                    f"GitHub API rate limit reached; reset timestamp: {reset}"
                ) from error
            raise ScoutError(
                f"GitHub API returned HTTP {error.code} for {path}"
            ) from error
        except (URLError, TimeoutError) as error:
            raise ScoutError(f"Could not reach GitHub API: {error}") from error
        except json.JSONDecodeError as error:
            raise ScoutError(f"GitHub returned invalid JSON for {path}") from error

    def list_all(self, path: str, limit: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while len(items) < limit:
            batch = self.get(f"{path}?state=open&per_page=100&page={page}")
            if batch is None:
                raise ScoutError(
                    f"Repository endpoint not found or inaccessible: {path}"
                )
            if not isinstance(batch, list) or not batch:
                break
            items.extend(item for item in batch if isinstance(item, dict))
            if len(batch) < 100:
                break
            page += 1
        return items[:limit]

    def read_repo_file(self, repo: str, path: str) -> str | None:
        payload = self.get(f"/repos/{repo}/contents/{path}")
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            return None
        try:
            return base64.b64decode(payload["content"], validate=False).decode("utf-8")
        except (KeyError, UnicodeDecodeError, ValueError):
            return None


def _labels(issue: dict[str, Any]) -> list[str]:
    result = []
    for label in issue.get("labels", []):
        if isinstance(label, dict) and isinstance(label.get("name"), str):
            result.append(label["name"])
    return result


def _tokens(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r"[a-z0-9]{3,}", text.lower())
        if word not in {"the", "and", "for", "with", "from", "that", "this"}
    }


def _referenced(issue: dict[str, Any], pull: dict[str, Any]) -> bool:
    number = str(issue.get("number", ""))
    body = f"{pull.get('title', '')}\n{pull.get('body') or ''}"
    issue_url = str(issue.get("html_url", ""))
    if issue_url and issue_url in body:
        return True
    if number and re.search(rf"(?<![\w])#{re.escape(number)}(?!\d)", body):
        return True
    pull_words = _tokens(str(pull.get("title", "")))
    issue_words = _tokens(str(issue.get("title", "")))
    if len(issue_words) < 3:
        return False
    overlap = len(pull_words & issue_words) / len(issue_words)
    return overlap >= 0.72


def _possible_prs(
    issue: dict[str, Any], pulls: list[dict[str, Any]]
) -> list[dict[str, str]]:
    matches = []
    for pull in pulls:
        if _referenced(issue, pull):
            matches.append(
                {
                    "title": str(pull.get("title", "(untitled PR)")),
                    "url": str(pull.get("html_url", "")),
                    "match": "issue reference or title overlap",
                }
            )
    return matches


def _rank(
    issue: dict[str, Any], possible_prs: list[dict[str, str]]
) -> tuple[int, list[str], bool]:
    names = {name.lower() for name in _labels(issue)}
    score = 0
    reasons: list[str] = []
    if names & GOOD_LABELS:
        score += 5
        reasons.append("has a good-first-issue or help-wanted label")
    if names & BUG_LABELS:
        score += 3
        reasons.append("is labeled as a bug")
    if "actionable" in names:
        score += 3
        reasons.append("is labeled actionable")
    assignees = issue.get("assignees") or []
    if assignees:
        score -= 2
        reasons.append("already assigned; check with the assignee before working")
    locked = bool(issue.get("locked"))
    if names & HOLD_LABELS:
        reasons.append("has a triage or maintainer hold label")
    if locked:
        score -= 5
        reasons.append("issue is locked")
    if not reasons:
        reasons.append("open issue; no contribution label found")
    if possible_prs:
        score -= 5
        reasons.append("possible existing PR match needs manual review")
    return score, reasons, bool(names & HOLD_LABELS) or locked


def _policy_signals(files: dict[str, str]) -> list[PolicySignal]:
    patterns = {
        "ask_maintainer_first": re.compile(
            r"\b(?:ask|check|discuss|seek)\b.{0,90}(?:maintainer|before contributing|before working)|"
            r"before (?:making|starting|contributing).{0,80}\b(?:ask|discuss|maintainer)\b",
            re.IGNORECASE,
        ),
        "submission_restriction": re.compile(
            r"(?:AI|bot|agent).{0,100}(?:do not|must not|not allowed|prohibited).{0,80}(?:PR|pull request|push|submit|contribution)|"
            r"(?:do not|must not|not allowed|prohibited).{0,60}(?:push|create|open).{0,40}(?:PR|pull request)|"
            r"(?:do not|must not|not allowed|prohibited).{0,80}(?:AI agent|bot-generated|pure code-agent)",
            re.IGNORECASE,
        ),
        "human_review_required": re.compile(
            r"human.{0,100}(?:review|understand|approve|take ownership)|"
            r"author.{0,100}(?:personally understand|review every|own every|take ownership)",
            re.IGNORECASE,
        ),
    }
    signals: list[PolicySignal] = []
    for source, text in files.items():
        normalized = " ".join(text.split())
        for kind, pattern in patterns.items():
            for match in pattern.finditer(normalized):
                boundaries = [
                    normalized.rfind(separator, 0, match.start())
                    for separator in (". ", "! ", "? ")
                ]
                previous_boundary = max(boundaries)
                start = (
                    previous_boundary + 2
                    if previous_boundary >= 0
                    else max(0, match.start() - 70)
                )
                next_boundaries = [
                    position
                    for separator in (". ", "! ", "? ")
                    if (position := normalized.find(separator, match.end())) >= 0
                ]
                end = (
                    min(next_boundaries) + 1
                    if next_boundaries
                    else min(len(normalized), match.end() + 80)
                )
                if end - start > 240:
                    start = max(start, match.start() - 70)
                    end = min(end, match.end() + 100)
                excerpt = normalized[start:end]
                signals.append(PolicySignal(kind, source, excerpt))
                if sum(signal.kind == kind for signal in signals) >= 3:
                    break
    return signals


def scan_repository(api: GitHubApi, repo: str, limit: int = 100) -> ScanResult:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ScoutError("Repository must use owner/name format")
    issues = api.list_all(f"/repos/{repo}/issues", limit)
    issues = [issue for issue in issues if "pull_request" not in issue]
    pulls = api.list_all(f"/repos/{repo}/pulls", 100)
    candidates = []
    for issue in issues:
        matches = _possible_prs(issue, pulls)
        score, reasons, hold = _rank(issue, matches)
        candidates.append(
            Candidate(
                number=int(issue["number"]),
                title=str(issue.get("title", "(untitled issue)")),
                url=str(issue.get("html_url", "")),
                labels=_labels(issue),
                assigned_to=[
                    str(assignee.get("login", ""))
                    for assignee in issue.get("assignees", [])
                    if isinstance(assignee, dict) and assignee.get("login")
                ],
                locked=bool(issue.get("locked")),
                score=score,
                reasons=reasons,
                triage_hold=hold,
                possible_prs=matches,
            )
        )
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.number))
    policy_files = {}
    for path in POLICY_PATHS:
        content = api.read_repo_file(repo, path)
        if content:
            policy_files[path] = content
    return ScanResult(
        repository=repo,
        candidates=candidates,
        policy_files=list(policy_files),
        policy_signals=_policy_signals(policy_files),
        open_pr_count=len(pulls),
    )


def _escape_markdown(text: str) -> str:
    specials = set("\\`*_{}[]()!|>")
    return "".join(f"\\{char}" if char in specials else char for char in text)


def _safe_github_url(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if (
        parsed.scheme == "https"
        and parsed.hostname == "github.com"
        and not parsed.username
    ):
        return value
    return None


def render_markdown(result: ScanResult) -> str:
    lines = [
        f"# Contribution scan: `{result.repository}`",
        "",
        f"Open pull requests checked: **{result.open_pr_count}**",
        "",
        "> Ranking is heuristic. Confirm issue state, duplicates, project rules, and scope with maintainers before contributing.",
        "",
        "## Candidate issues",
        "",
    ]
    if not result.candidates:
        lines.append("No open issues were returned.")
    for issue in result.candidates:
        label_text = (
            ", ".join(_escape_markdown(label) for label in issue.labels) or "no labels"
        )
        hold = (
            " **HOLD: issue locked or triage/maintainer restricted**"
            if issue.triage_hold
            else ""
        )
        title = _escape_markdown(issue.title)
        issue_url = _safe_github_url(issue.url)
        heading = (
            f"### [{issue.number}]({issue_url}) — {title}"
            if issue_url
            else f"### #{issue.number} — {title}"
        )
        assignment = (
            "Assigned to: "
            + ", ".join(_escape_markdown(login) for login in issue.assigned_to)
            if issue.assigned_to
            else "Unassigned"
        )
        lines.extend(
            [
                heading,
                f"Score: **{issue.score}** · Labels: {label_text}{hold}",
                assignment,
                "Evidence: "
                + "; ".join(_escape_markdown(reason) for reason in issue.reasons),
            ]
        )
        if issue.possible_prs:
            lines.append("Possible existing PRs (manual check required):")
            for pull in issue.possible_prs:
                pull_url = _safe_github_url(pull["url"])
                pull_title = _escape_markdown(pull["title"])
                lines.append(
                    f"- [{pull_title}]({pull_url})" if pull_url else f"- {pull_title}"
                )
        lines.append("")
    lines.extend(["## Repository policy signals", ""])
    if not result.policy_files:
        lines.append("No common contribution-policy file was found.")
    else:
        lines.append("Read: " + ", ".join(f"`{path}`" for path in result.policy_files))
        if not result.policy_signals:
            lines.append(
                "No known policy phrases were detected; absence of a signal is not proof of permission."
            )
        for signal in result.policy_signals:
            lines.append(
                f"- **{_escape_markdown(signal.kind)}** (`{signal.source}`): "
                f"{_escape_markdown(signal.excerpt)}"
            )
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="contrib-scout",
        description="Rank open-source issues with duplicate-PR and contribution-policy evidence.",
    )
    parser.add_argument("repository", help="GitHub repository in owner/name format")
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum open issues to inspect (default: 100)",
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)
    if args.limit < 1 or args.limit > 500:
        parser.error("--limit must be between 1 and 500")
    try:
        result = scan_repository(
            GitHubApi(os.environ.get("GITHUB_TOKEN")), args.repository, args.limit
        )
    except ScoutError as error:
        print(f"contrib-scout: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(asdict(result), indent=2))
    else:
        print(render_markdown(result), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
