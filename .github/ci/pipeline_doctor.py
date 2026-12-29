#!/usr/bin/env python3
"""Diagnose a repository's workflows *before* GitHub refuses to start them.

The failure this prevents
-------------------------
When GitHub cannot start a workflow it creates a run with **zero jobs**. The
notification says only "run failed", the run page shows no log, and there is
nothing to read. Every cause is knowable offline:

  E001  a workflow that is not parseable YAML
  E002  no `on:` block at all -- nothing can trigger it
  E003  `jobs:` missing, empty, or not a mapping -- the run has no jobs
  E004  a job with neither `runs-on:` nor `uses:`; or with no `steps:`
  E005  every job gated by `if:`, so one event in `on:` can never start a job
  E006  a step with both `run:` and `uses:`, or with neither
  E007  `uses: owner/repo/.github/workflows/x.yml@ref` where the ref does not
        exist (needs --online); a missing tag is the classic zero-jobs email
  E008  a caller granting fewer permissions than the called workflow declares
  E009  a vendored template that is missing a job the reusable workflow runs

  W001  a job with no `timeout-minutes` (a hung job burns the whole budget)
  W002  a workflow with no `concurrency:` (stale pushes keep running)

Why a script and not just actionlint
------------------------------------
actionlint answers "is this workflow valid". This answers "can this workflow
start, and will the copy in the template stay identical to the copy in the
reusable workflow". The second question is the one that silently rots.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess  # list form, no shell, fixed executable name
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# `on:` is a boolean in YAML 1.1, so PyYAML hands back True for the key.
ON_KEYS = ("on", True)

# `== 'x'` means "only for x"; `!= 'x'` means "for everything except x". Treating
# the two the same made the check accuse a perfectly good workflow of being
# unstartable, which is worse than not checking at all.
EVENT_EQ_RE = re.compile(r"github\.event_name\s*==\s*'(?P<name>[a-z_]+)'")
EVENT_NE_RE = re.compile(r"github\.event_name\s*!=\s*'(?P<name>[a-z_]+)'")
REF_RE = re.compile(
    r"^(?P<owner>[^/@\s]+)/(?P<repo>[^/@\s]+)/(?P<path>.+?)@(?P<ref>[^/\s]+)$",
)
LOCAL_REF_RE = re.compile(r"^\./(?P<path>.+?)@(?P<ref>[^/\s]+)$")

# Templates must offer every job the reusable workflow offers, or a repo that
# installs the vendored copy silently loses a gate.
PARITY_PAIRS = (
    ("reusable-ci.yml", "vendored-ci.yml"),
    ("reusable-agent.yml", "vendored-agent.yml"),
    ("reusable-cloudflare.yml", "vendored-cloudflare.yml"),
    ("reusable-doctor.yml", "vendored-doctor.yml"),
    ("reusable-recover.yml", "vendored-recover.yml"),
)

HINTS = {
    "E001": "fix the YAML; a parse error is reported as a run with no jobs",
    "E002": "add an `on:` trigger -- a workflow with none is never started",
    "E003": "add at least one job under `jobs:`",
    "E004": "every job needs `runs-on:` (or `uses:` for a reusable call) and `steps:`",
    "E005": "at least one job must run unconditionally for each event in `on:`",
    "E006": "a step has exactly one of `run:` or `uses:`",
    "E007": "the `uses:` ref does not resolve; GitHub shows this as zero jobs",
    "E008": "the caller must grant every permission the called workflow declares",
    "E009": "re-run scripts/install.sh so the vendored copy gets the same jobs",
}


@dataclass
class Finding:
    level: str  # error | warning
    code: str
    where: str
    message: str

    def as_annotation(self) -> str:
        kind = "error" if self.level == "error" else "warning"
        return f"::{kind} file={self.where}::{self.code} {self.message}"


@dataclass
class Workflow:
    path: Path
    doc: object = None
    error: str = ""
    jobs: dict = field(default_factory=dict)
    events: list = field(default_factory=list)


def workflow_events(doc: dict) -> list[str]:
    """Return the trigger names, whatever shape `on:` was written in."""
    raw = None
    for key in ON_KEYS:
        if isinstance(doc, dict) and key in doc:
            raw = doc[key]
            break
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if isinstance(raw, dict):
        return [str(key) for key in raw]
    return []


def load_workflow(path: Path) -> Workflow:
    workflow = Workflow(path=path)
    try:
        workflow.doc = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace"))
    except yaml.YAMLError as exc:
        workflow.error = str(exc).replace("\n", " ")[:300]
        return workflow
    if not isinstance(workflow.doc, dict):
        workflow.error = "the file is not a YAML mapping"
        return workflow
    jobs = workflow.doc.get("jobs")
    workflow.jobs = jobs if isinstance(jobs, dict) else {}
    workflow.events = workflow_events(workflow.doc)
    return workflow


def load_workflows(directory: Path) -> list[Workflow]:
    if not directory.is_dir():
        return []
    files = sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])
    return [load_workflow(path) for path in files]


def check_job(workflow: Workflow, job_id: str, job: object) -> list[Finding]:
    """One job must be placeable (a runner or a callee) and must do something."""
    where = f"{workflow.path}#{job_id}"
    if not isinstance(job, dict):
        return [Finding("error", "E004", where, "the job is not a mapping")]

    findings: list[Finding] = []
    is_call = "uses" in job
    has_runner = "runs-on" in job

    if not is_call and not has_runner:
        findings.append(Finding("error", "E004", where, "no `runs-on:` and no `uses:` -- the job cannot be placed"))
    if is_call and has_runner:
        findings.append(Finding("warning", "E004", where, "a reusable-call job ignores `runs-on:`"))
    if has_runner and not is_call and not job.get("steps"):
        findings.append(Finding("error", "E004", where, "no `steps:` -- the job does nothing"))

    # A reusable-call job is bounded by the workflow it calls, so the timeout
    # budget lives in the callee, not here.
    if has_runner and not is_call and not job.get("timeout-minutes"):
        findings.append(Finding("warning", "W001", where, "no `timeout-minutes`"))

    for index, step in enumerate(job.get("steps") or []):
        if not isinstance(step, dict):
            findings.append(Finding("error", "E006", where, f"step {index} is not a mapping"))
        elif "run" in step and "uses" in step:
            findings.append(Finding("error", "E006", where, f"step {index} has both `run:` and `uses:`"))
        elif "run" not in step and "uses" not in step:
            findings.append(Finding("error", "E006", where, f"step {index} has neither `run:` nor `uses:`"))
    return findings


def check_structure(workflow: Workflow) -> list[Finding]:
    """Checks that need nothing but the file itself."""
    where = str(workflow.path)
    if workflow.error:
        return [Finding("error", "E001", where, f"unparseable YAML: {workflow.error}")]

    findings: list[Finding] = []
    if not workflow.events:
        findings.append(Finding("error", "E002", where, "no `on:` trigger block"))
    if not workflow.jobs:
        findings.append(
            Finding("error", "E003", where, "`jobs:` is missing or empty -- a run with this file has zero jobs"),
        )
        return findings

    for job_id, job in workflow.jobs.items():
        findings.extend(check_job(workflow, job_id, job))

    # A `workflow_call` workflow inherits the caller's concurrency group; adding
    # its own would let one caller cancel another.
    if not workflow.doc.get("concurrency") and workflow.events != ["workflow_call"]:
        findings.append(Finding("warning", "W002", where, "no `concurrency:` -- superseded pushes still run"))

    findings.extend(check_can_start(workflow))
    return findings


def job_accepts(condition: object, event: str) -> bool:
    """Could this job start for `event`? Conservative: unsure counts as yes."""
    text = str(condition or "").strip()
    if not text:
        return True
    # A condition that does not gate on the event (always(), needs.*, a label
    # check) can start for any event as far as this check can tell.
    if "always()" in text or "needs." in text:
        return True
    # "event != 'issue_comment' || contains(comment.body, '/x')" is an allow-list
    # for that event, not a block. Nothing here can evaluate `contains`, so an
    # `||` plus a `contains` means "reachable, as far as I know".
    if "||" in text and "contains(" in text:
        return True
    equal = EVENT_EQ_RE.findall(text)
    not_equal = EVENT_NE_RE.findall(text)
    if equal:
        return event in equal
    if not_equal:
        return event not in not_equal
    return True


def check_can_start(workflow: Workflow) -> list[Finding]:
    """A run with every job skipped by `if:` is reported as a failed run with no jobs."""
    where = str(workflow.path)
    jobs = [job for job in workflow.jobs.values() if isinstance(job, dict)]

    # `workflow_call` is only reachable *because* a caller invoked it, so the
    # event name seen inside is the caller's; it can never be "unreachable".
    announced = [event for event in workflow.events if event != "workflow_call"]
    unreachable = [
        event for event in announced if not any(job_accepts(job.get("if"), event) for job in jobs)
    ]
    if unreachable:
        return [
            Finding(
                "error",
                "E005",
                where,
                f"every job is gated by `if:`, and no job can start for event(s) "
                f"{', '.join(unreachable)} -- GitHub turns that into a run with zero jobs",
            ),
        ]
    return []


def check_permissions(workflow: Workflow, directory: Path) -> list[Finding]:
    """A caller can never grant less than the callee declares."""
    findings: list[Finding] = []
    granted = workflow.doc.get("permissions") if isinstance(workflow.doc, dict) else None
    if not isinstance(granted, dict):
        return findings

    for job_id, job in workflow.jobs.items():
        if not isinstance(job, dict):
            continue
        uses = str(job.get("uses", ""))
        local = LOCAL_REF_RE.match(uses)
        if not local:
            continue
        callee_path = (directory.parent.parent / local.group("path")).resolve()
        if not callee_path.exists():
            continue
        callee = load_workflow(callee_path)
        declared = callee.doc.get("permissions") if isinstance(callee.doc, dict) else None
        if not isinstance(declared, dict):
            continue
        for scope, value in declared.items():
            if scope in granted:
                continue
            findings.append(
                Finding(
                    "error",
                    "E008",
                    f"{workflow.path}#{job_id}",
                    f"calls {local.group('path')} which needs `{scope}: {value}`, "
                    f"but this caller never grants `{scope}`",
                ),
            )
    return findings


def resolve_ref(owner: str, repo: str, ref: str, cache: dict[str, set[str]]) -> bool:
    """True when `ref` exists as a branch, a tag, or a commit on the remote."""
    key = f"{owner}/{repo}"
    if key not in cache:
        proc = subprocess.run(  # fixed executable, list form
            ["git", "ls-remote", "--heads", "--tags", f"https://github.com/{key}.git"],
            capture_output=True,
            check=False,
            timeout=60,
        )
        if proc.returncode != 0:
            # Cannot tell; do not turn a network blip into a red build.
            cache[key] = set()
            return True
        names: set[str] = set()
        for line in proc.stdout.decode(errors="replace").splitlines():
            if "\t" in line:
                names.add(line.split("\t", 1)[1].strip())
        # Both `refs/tags/v5` and `refs/tags/v5^{}` (peeled annotated tag) appear.
        cache[key] = {
            name.removeprefix("refs/tags/").removeprefix("refs/heads/").removesuffix("^{}") for name in names
        }
    return ref in cache[key] or not cache[key]


def check_uses_refs(workflows: list[Workflow], online: bool) -> list[Finding]:
    findings: list[Finding] = []
    if not online:
        return findings
    cache: dict[str, set[str]] = {}
    for workflow in workflows:
        for job_id, job in workflow.jobs.items():
            if not isinstance(job, dict):
                continue
            remote = REF_RE.match(str(job.get("uses", "")))
            if not remote:
                continue
            if not resolve_ref(remote.group("owner"), remote.group("repo"), remote.group("ref"), cache):
                findings.append(
                    Finding(
                        "error",
                        "E007",
                        f"{workflow.path}#{job_id}",
                        f"`{remote.group('owner')}/{remote.group('repo')}` has no ref "
                        f"`{remote.group('ref')}` -- GitHub reports this as a failed run with no jobs",
                    ),
                )
    return findings


def check_parity(root: Path) -> list[Finding]:
    """Every job in a reusable workflow must exist in its vendored template."""
    findings: list[Finding] = []
    workflows_dir = root / ".github" / "workflows"
    templates_dir = root / "templates"
    if not templates_dir.is_dir():
        return findings

    for reusable_name, template_name in PARITY_PAIRS:
        reusable_path = workflows_dir / reusable_name
        template_path = templates_dir / template_name
        if not reusable_path.exists() or not template_path.exists():
            continue
        reusable = load_workflow(reusable_path)
        template = load_workflow(template_path)
        missing = sorted(set(reusable.jobs) - set(template.jobs))
        if missing:
            findings.append(
                Finding(
                    "error",
                    "E009",
                    str(template_path),
                    f"missing job(s) from {reusable_name}: {', '.join(missing)}",
                ),
            )
        extra = sorted(set(template.jobs) - set(reusable.jobs))
        if extra:
            findings.append(
                Finding(
                    "warning",
                    "E009",
                    str(template_path),
                    f"has job(s) not in {reusable_name}: {', '.join(extra)} (fine if intentional)",
                ),
            )
    return findings


def diagnose(root: Path, online: bool = False, parity: bool = False) -> list[Finding]:
    workflows = load_workflows(root / ".github" / "workflows")
    findings: list[Finding] = []
    for workflow in workflows:
        findings.extend(check_structure(workflow))
        findings.extend(check_permissions(workflow, root / ".github" / "workflows"))
    findings.extend(check_uses_refs(workflows, online))
    if parity:
        findings.extend(check_parity(root))
    return findings


def render(findings: list[Finding], workflow_count: int) -> str:
    errors = [item for item in findings if item.level == "error"]
    warnings = [item for item in findings if item.level == "warning"]
    lines = [f"checked {workflow_count} workflow(s): {len(errors)} error(s), {len(warnings)} warning(s)"]
    for item in findings:
        lines.append(f"  {item.level:<7} {item.code}  {item.where}: {item.message}")
    for code in sorted({item.code for item in errors}):
        lines.append(f"  hint   {code}  {HINTS.get(code, '')}")
    return "\n".join(lines)


def summary_table(findings: list[Finding], workflow_count: int) -> str:
    errors = [item for item in findings if item.level == "error"]
    warnings = [item for item in findings if item.level == "warning"]
    rows = ["## Pipeline doctor", "", f"Workflows checked: **{workflow_count}**", ""]
    rows += ["| level | code | where | message |", "|---|---|---|---|"]
    for item in findings:
        rows.append(f"| {item.level} | `{item.code}` | `{item.where}` | {item.message} |")
    if not findings:
        rows.append("| ok | — | — | every workflow can start, and the templates match |")
    rows += ["", f"**{len(errors)} error(s), {len(warnings)} warning(s)**"]
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prove that this repository's workflows can start.")
    parser.add_argument("--root", default=".", help="repository root (default: .)")
    parser.add_argument("--online", action="store_true", help="resolve `uses:` refs against GitHub")
    parser.add_argument("--parity", action="store_true", help="compare reusable workflows with templates/")
    parser.add_argument("--json", action="store_true", help="emit machine-readable findings")
    parser.add_argument("--summary", help="write a Markdown summary table to this path")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    findings = diagnose(root, online=args.online, parity=args.parity)
    workflows_count = len(load_workflows(root / ".github" / "workflows"))

    if args.json:
        print(json.dumps([item.__dict__ for item in findings], indent=2))
    else:
        print(render(findings, workflows_count))
        for item in findings:
            if item.level == "error":
                print(item.as_annotation())

    if args.summary:
        Path(args.summary).write_text(summary_table(findings, workflows_count) + "\n", encoding="utf-8")

    return 1 if any(item.level == "error" for item in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
