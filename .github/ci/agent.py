#!/usr/bin/env python3
"""One agent for every GitHub surface: PRs, issues, comments, commits, pushes.

GitHub dispatches an event to a workflow inside the repository the event
happened in, so "one agent for all repos" means: this file lives once in
ci-workflows, and every repo gets a small caller that points at it.

Handlers, by event:
  pull_request                     review the diff (rule engine, optional prose)
  issues                           triage the report
  issue_comment                    run a /command from a trusted author
  pull_request_review_comment      same commands, replied in the thread
  schedule / workflow_dispatch     stale sweep
  push                             handled in YAML (needs the git tree)

Security properties that are not negotiable:
  * Commands are only honoured from OWNER / MEMBER / COLLABORATOR. A public
    repo otherwise hands a stranger the ability to spend the token.
  * The bot never merges, never closes a PR, and never approves without a
    separate reviewer identity.
  * Every handler degrades to a comment when it cannot act.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import UTC, datetime, timedelta

import ai_review as review
import review_engine as engine

EVENT = os.environ.get("EVENT_NAME", "")
ACTION = os.environ.get("EVENT_ACTION", "")
REPO = os.environ["GITHUB_REPOSITORY"]
NUMBER = os.environ.get("NUMBER", "")
STALE_DAYS = int(os.environ.get("STALE_DAYS", "30"))

# Only these may drive the agent. author_association is set by GitHub, not by
# the commenter, so it cannot be spoofed.
WRITE_ROLES = {"OWNER", "MEMBER", "COLLABORATOR"}

COMMAND_RE = re.compile(r"^\s*/([a-z][a-z-]*)\b\s*(.*)$", re.IGNORECASE)

HELP = """### Commands

| command | what it does |
|---|---|
| `/review` | re-run the review on this PR |
| `/check` | rule-engine findings only, no prose |
| `/triage` | re-triage this issue |
| `/label a, b` | add existing labels |
| `/help` | this message |

Only repository owners, members and collaborators can run commands."""


def parse_command(body: str) -> tuple[str, str] | None:
    """Return (command, args) for the first command line, else None."""
    for line in (body or "").splitlines():
        match = COMMAND_RE.match(line)
        if match:
            return match.group(1).lower(), match.group(2).strip()
    return None


def is_trusted(association: str) -> bool:
    return (association or "").upper() in WRITE_ROLES


def parse_labels(args: str) -> list[str]:
    return [chunk.strip() for chunk in args.split(",") if chunk.strip()][:6]


def needs_stale(updated_at: str, days: int, now: datetime | None = None) -> bool:
    """True when an item has been idle past the threshold."""
    if not updated_at:
        return False
    now = now or datetime.now(UTC)
    try:
        updated = datetime.fromisoformat(updated_at)
    except ValueError:
        return False
    return (now - updated) > timedelta(days=days)


# ------------------------------------------------------------------ handlers


def handle_pull_request() -> int:
    diff_path = os.environ.get("DIFF_PATH", "pr.diff")
    if not os.path.exists(diff_path):
        review.upsert_comment(f"{review.MARKER}\n⚠️ Could not read the diff; skipped this run.")
        return 0

    with open(diff_path, errors="replace") as handle:
        diff = handle.read()[: review.MAX_DIFF]

    findings, stats = engine.review_diff(diff)
    verdict = engine.verdict_for(findings)
    labels = engine.labels_for(findings, stats)
    pr = review.gh_api(f"/repos/{REPO}/pulls/{NUMBER}")
    summary = review.enrich(findings, f"{pr.get('title', '')}\n\n{(pr.get('body') or '')[:1500]}")
    model = review.MODEL if summary else ""

    previous = review.upsert_comment(review.render_pr(findings, stats, verdict, summary, model))
    review.ensure_labels(labels)
    print(f"verdict={verdict} findings={len(findings)} previous={previous or 'none'}")

    if verdict != previous:
        event = {"block": "REQUEST_CHANGES", "pass": "APPROVE"}.get(verdict, "COMMENT")
        review.submit_review(event, review._review_body(findings, stats, verdict))
    else:
        print("verdict unchanged — comment updated, no new review filed")

    if os.environ.get("GATE_STRICT") == "1" and verdict == "block":
        return 1
    return 0


def handle_issue() -> int:
    issue = review.gh_api(f"/repos/{REPO}/issues/{NUMBER}")
    title, body = issue.get("title", ""), issue.get("body") or ""
    findings = engine.issue_signals(title, body)
    labels = engine.issue_labels(title, body)
    review.upsert_comment(review.render_issue(findings, labels, ""))
    review.ensure_labels(labels)
    print(f"issue triaged: {len(findings)} finding(s) labels={labels}")
    return 0


def reply(body: str) -> None:
    """Answer in the right place: a review thread or the issue conversation."""
    is_review_thread = os.environ.get("IS_REVIEW_THREAD") == "1"
    if is_review_thread:
        comment_id = os.environ.get("COMMENT_ID", "")
        try:
            review.gh_api(
                f"/repos/{REPO}/pulls/{NUMBER}/comments/{comment_id}/replies",
                "POST",
                {"body": body},
            )
            return
        except Exception as exc:  # noqa: BLE001 - fall back to a normal comment
            print(f"thread reply failed, commenting instead: {exc}", file=sys.stderr)
    review.gh_api(f"/repos/{REPO}/issues/{NUMBER}/comments", "POST", {"body": body})


def handle_comment() -> int:
    payload = os.environ.get("COMMENT_BODY", "")
    association = os.environ.get("COMMENT_ASSOCIATION", "")

    parsed = parse_command(payload)
    if parsed is None:
        return 0  # ordinary conversation, not addressed to the agent

    command, args = parsed
    if not is_trusted(association):
        reply(f"`/{command}` needs write access. Your association is `{association or 'unknown'}`.")
        return 0

    if command == "help":
        reply(HELP)
    elif command in {"review", "check"}:
        if os.environ.get("IS_PULL_REQUEST") != "1":
            reply("`/review` only works on a pull request.")
            return 0
        # Force a fresh verdict comparison by clearing the recorded state.
        comments = review.gh_api(f"/repos/{REPO}/issues/{NUMBER}/comments?per_page=100")
        for item in comments:
            if review.MARKER in (item.get("body") or ""):
                review.gh_api(
                    f"/repos/{REPO}/issues/comments/{item['id']}",
                    "PATCH",
                    {"body": "re-running review…"},
                )
                break
        os.environ["DIFF_PATH"] = os.environ.get("DIFF_PATH", "pr.diff")
        return handle_pull_request()
    elif command == "triage":
        return handle_issue()
    elif command == "label":
        labels = parse_labels(args)
        if not labels:
            reply("Usage: `/label bug, needs-tests`")
            return 0
        review.ensure_labels(labels)
        reply(f"Labels requested: {', '.join(f'`{name}`' for name in labels)}")
    else:
        reply(f"Unknown command `/{command}`.\n\n{HELP}")
    return 0


def handle_stale() -> int:
    cutoff = datetime.now(UTC) - timedelta(days=STALE_DAYS)
    items = review.gh_api(f"/repos/{REPO}/issues?state=open&per_page=100&sort=updated&direction=asc")
    marked = 0
    for item in items:
        labels = {label["name"] for label in item.get("labels", [])}
        if "stale" in labels or "pinned" in labels:
            continue
        if not needs_stale(item.get("updated_at", ""), STALE_DAYS):
            continue
        review.gh_api(f"/repos/{REPO}/issues/{item['number']}/labels", "POST", {"labels": ["stale"]})
        kind = "PR" if item.get("pull_request") else "issue"
        review.gh_api(
            f"/repos/{REPO}/issues/{item['number']}/comments",
            "POST",
            {
                "body": f"This {kind} has had no activity for {STALE_DAYS} days and is now "
                f"marked `stale`. Comment to keep it open — it closes after another "
                f"{STALE_DAYS} days of silence."
            },
        )
        marked += 1
    print(f"stale sweep: {marked} of {len(items)} open item(s) past {cutoff.date()}")
    return 0


def main() -> int:
    if EVENT == "pull_request":
        return handle_pull_request()
    if EVENT == "issues":
        return handle_issue()
    if EVENT in {"issue_comment", "pull_request_review_comment"}:
        return handle_comment()
    if EVENT in {"schedule", "workflow_dispatch"}:
        return handle_stale()
    print(f"no handler for event '{EVENT}', nothing to do", file=sys.stderr)
    return 0


def run() -> int:
    """Entry point. Never turns a visitor's PR red because of our tooling."""
    try:
        return main()
    except Exception as exc:  # noqa: BLE001 - a review bot must not fail a PR
        print(f"::warning::agent skipped: {exc}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(run())
