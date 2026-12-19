#!/usr/bin/env python3
"""Deterministic PR review engine.

Runs with no API key, no model, no network. Every finding here is a claim
about text that is actually in the diff, so it cannot hallucinate. The LLM
layer in ai_review.py is optional and only adds prose on top of this.

Severity contract:
  block = a defect that must not merge (secret, injection, auth bypass)
  warn  = real risk or missing proof (no tests, unsafe default)
  nit   = style / hygiene, the author may ignore it
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_FINDINGS = 14


@dataclass
class Finding:
    severity: str
    file: str
    note: str
    rule: str = ""
    line: int = 0


# ---------------------------------------------------------------- line rules
# (severity, rule id, regex, message). Applied to added lines only.
LINE_RULES: list[tuple[str, str, str, str]] = [
    # --- security -----------------------------------------------------------
    (
        "block",
        "sec/secret",
        r"(ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})",
        "committed credential — rotate it, don't just delete the line",
    ),
    ("block", "sec/eval", r"\b(eval|exec)\s*\(", "eval/exec on any input is remote code execution"),
    (
        "block",
        "sec/shell-inject",
        r"subprocess\.(run|call|Popen)\([^)]*shell\s*=\s*True",
        "shell=True + string arg is command injection",
    ),
    ("block", "sec/os-system", r"\bos\.system\s*\(", "os.system has no argument escaping — use subprocess with a list"),
    (
        "block",
        "sec/sql-fstring",
        r"(execute|executemany)\s*\(\s*f?[\"'].*(SELECT|INSERT|UPDATE|DELETE).*(\{|\+|%s?[\"']\s*%)",
        "SQL built by concatenation/f-string — use parameters",
    ),
    ("block", "sec/verify-off", r"verify\s*=\s*False", "TLS verification disabled"),
    ("block", "sec/pickle", r"\b(pickle|cPickle)\.loads?\s*\(", "unpickling untrusted data executes code"),
    ("block", "sec/yaml-unsafe", r"yaml\.load\s*\((?![^)]*Loader)", "yaml.load without SafeLoader can build objects"),
    ("block", "sec/jwt-noverify", r"(verify_signature|verify)\s*[:=]\s*False", "JWT signature check disabled"),
    ("block", "sec/cors-star", r"allow_origins\s*=\s*\[\s*[\"']\*[\"']", "wildcard CORS — any site can call this API"),
    (
        "block",
        "sec/innerhtml",
        r"(dangerouslySetInnerHTML|\.innerHTML\s*=|document\.write\s*\()",
        "HTML injection sink — sanitize or use text",
    ),
    ("block", "sec/hardcoded-pw", r"(?i)pass(word)?\s*=\s*[\"'][^\"']{6,}[\"']", "hardcoded password literal"),
    (
        "warn",
        "sec/md5-sha1",
        r"hashlib\.(md5|sha1)\b|createHash\(\s*['\"](md5|sha1)['\"]",
        "md5/sha1 are not suitable for passwords or integrity",
    ),
    (
        "warn",
        "sec/token-storage",
        r"localStorage\.setItem\(\s*['\"][^'\"]*(token|jwt|auth)",
        "tokens in localStorage are readable by any XSS",
    ),
    ("warn", "sec/chmod-777", r"chmod\s*\(?[\"']?0?777", "world-writable permissions"),
    # --- reliability --------------------------------------------------------
    ("warn", "rel/bare-except", r"except\s*:", "bare except swallows KeyboardInterrupt and bugs"),
    ("warn", "rel/except-pass", r"except\s+[^:]+:\s*pass\s*$", "silently swallowed exception"),
    (
        "warn",
        "rel/no-timeout",
        r"(requests|httpx)\.(get|post|put|delete|patch|request)\s*\((?![^)]*timeout)",
        "HTTP call without a timeout will hang forever",
    ),
    (
        "warn",
        "rel/mutable-default",
        r"def\s+\w+\([^)]*=\s*(\[\]|\{\})",
        "mutable default argument is shared across calls",
    ),
    ("warn", "rel/while-true", r"^\s*while\s+True\s*:", "unbounded loop — confirm there is a break"),
    ("warn", "rel/eq-none", r"[!=]=\s*None\b", "use 'is None', not '== None'"),
    ("nit", "rel/broad-except", r"except\s+Exception\s+as", "catch the specific exception you can handle"),
    # --- hygiene ------------------------------------------------------------
    ("nit", "hyg/debug-print", r"^\s*(print\(|console\.log\()", "debug output left in — use a logger"),
    ("nit", "hyg/todo", r"\b(TODO|FIXME|XXX|HACK)\b", "unresolved marker added in this PR"),
    (
        "nit",
        "hyg/skip-test",
        r"(@unittest\.skip|pytest\.mark\.(skip|xfail)|\.(only|skip)\()",
        "a test was skipped or focused",
    ),
    ("nit", "hyg/noqa", r"#\s*(type:\s*ignore|noqa)\b", "suppression added — say why in the comment"),
]

# ------------------------------------------------------------------ file rules
WORKFLOW_INJECTION = re.compile(
    r"\$\{\{\s*github\.event\.(issue|pull_request|comment|review|head_commit|commits)"
    r"(\.body|\.title|\.head\.ref|\.message)[^}]*\}\}"
)
UNPINNED_ACTION = re.compile(r"^\s*-?\s*uses:\s*([\w.-]+/[\w.-]+)@(v[\d.]+|main|master|latest)\s*$")

# Windows-only surfaces that make a test unrunnable on a Linux runner.
WINDOWS_API = re.compile(
    r"win32com|pythoncom|pywin32|winreg|SAPI|shell32|user32|"
    r"ctypes\.windll|NeedCurrentDirectoryForExePath"
)
# Faking the platform instead of guarding it: this breaks the stdlib, not just
# the app, because subprocess itself branches on sys.platform.
PLATFORM_FAKE = re.compile(r"""(patch|monkeypatch)\w*\(\s*["'][\w.]*\.?sys\.platform["']\s*,\s*["']win32["']""")
PLATFORM_GUARD = re.compile(r"skipUnless|skipIf|skip\(|WINDOWS_ONLY|require_?windows|@pytest\.mark\.win32")

TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*\.py$|[._-](test|spec)\.[jt]sx?$")

# Extensions we are willing to read for structure checks.
CODE_EXT = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".vue",
    ".svelte",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".cs",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".sh",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
    ".sql",
    ".html",
    ".css",
}


@dataclass
class Stats:
    files: int = 0
    added: int = 0
    removed: int = 0
    code_files: int = 0
    test_files: int = 0
    workflow_files: int = 0
    names: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "files": self.files,
            "added": self.added,
            "removed": self.removed,
            "has_tests": self.test_files > 0,
            "touches_ci": self.workflow_files > 0,
        }


def parse_diff(diff: str) -> tuple[Stats, list[tuple[str, int, str]]]:
    """Return (stats, [(file, lineno, added_line)])."""
    st = Stats()
    added: list[tuple[str, int, str]] = []
    current = ""
    lineno = 0
    seen: set[str] = set()
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            parts = raw.split(" b/")
            current = parts[-1] if len(parts) > 1 else ""
            if current not in seen:
                seen.add(current)
                st.names.append(current)
                st.files += 1
                ext = "." + current.rsplit(".", 1)[-1].lower() if "." in current else ""
                if ext in CODE_EXT:
                    st.code_files += 1
                if TEST_PATH.search(current):
                    st.test_files += 1
                if current.startswith(".github/workflows/"):
                    st.workflow_files += 1
            continue
        if raw.startswith(("@@", "---", "+++")):
            if raw.startswith("@@"):
                match = re.search(r"\+(\d+)", raw)
                lineno = int(match.group(1)) if match else 1
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added.append((current, lineno, raw[1:]))
            st.added += 1
            lineno += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            st.removed += 1
        else:
            lineno += 1
    return st, added


def review_diff(diff: str) -> tuple[list[Finding], Stats]:
    st, added = parse_diff(diff)
    findings: list[Finding] = []
    per_rule: dict[str, int] = {}

    for path, lineno, text in added:
        for severity, rule, pattern, message in LINE_RULES:
            if per_rule.get(rule, 0) >= 3:
                continue  # same rule 3x is enough to make the point
            if re.search(pattern, text):
                per_rule[rule] = per_rule.get(rule, 0) + 1
                findings.append(Finding(severity, path, message, rule, lineno))

    # --- workflow safety ----------------------------------------------------
    if st.workflow_files:
        for path, lineno, text in added:
            if not path.startswith(".github/workflows/"):
                continue
            if WORKFLOW_INJECTION.search(text):
                findings.append(
                    Finding(
                        "block",
                        path,
                        "untrusted github.event text interpolated into a command — script injection",
                        "ci/expr-injection",
                        lineno,
                    )
                )
            match = UNPINNED_ACTION.match(text)
            if match:
                findings.append(
                    Finding(
                        "nit",
                        path,
                        f"{match.group(1)} pinned to {match.group(2)} — pin the commit SHA",
                        "ci/unpinned",
                        lineno,
                    )
                )

    # --- proof / process ----------------------------------------------------
    if st.code_files and not st.test_files and st.added > 60:
        findings.append(
            Finding(
                "warn",
                "-",
                f"{st.added} added lines across {st.code_files} code file(s), no test touched",
                "proc/no-tests",
            )
        )
    if st.added > 900:
        findings.append(
            Finding("warn", "-", f"PR adds {st.added} lines — split before asking anyone to review", "proc/size")
        )
    if any(p.endswith(("requirements.txt", "package.json")) for p in st.names) and st.added > 0:
        lock = any(p.endswith(("package-lock.json", "poetry.lock", "uv.lock", "yarn.lock")) for p in st.names)
        if not lock:
            findings.append(
                Finding("warn", "-", "dependency manifest changed without a lockfile update", "proc/lockfile")
            )
    findings.extend(test_platform_findings(added))

    order = {"block": 0, "warn": 1, "nit": 2}
    findings.sort(key=lambda f: (order.get(f.severity, 3), f.rule))
    return findings[:MAX_FINDINGS], st


def test_platform_findings(added: list[tuple[str, int, str]]) -> list[Finding]:
    """A test that needs Windows but is not guarded breaks every ubuntu run.

    Checked per file: one guard anywhere in the added lines is enough.
    """
    by_file: dict[str, list[tuple[int, str]]] = {}
    for path, lineno, text in added:
        if TEST_PATH.search(path):
            by_file.setdefault(path, []).append((lineno, text))

    out: list[Finding] = []
    for path, lines in by_file.items():
        guarded = any(PLATFORM_GUARD.search(text) for _, text in lines)
        faked = [(lineno, text) for lineno, text in lines if PLATFORM_FAKE.search(text)]
        needs_windows = any(WINDOWS_API.search(text) for _, text in lines)

        for lineno, _ in faked[:2]:
            out.append(
                Finding(
                    "warn",
                    path,
                    "patching sys.platform to win32 breaks subprocess on Linux — guard the test instead",
                    "test/platform-fake",
                    lineno,
                )
            )
        if needs_windows and not guarded:
            line = next(ln for ln, text in lines if WINDOWS_API.search(text))
            out.append(
                Finding(
                    "warn",
                    path,
                    "test uses a Windows-only API with no platform guard — it will fail on ubuntu runners",
                    "test/unguarded-windows",
                    line,
                )
            )
    return out


def verdict_for(findings: list[Finding]) -> str:
    if any(f.severity == "block" for f in findings):
        return "block"
    if any(f.severity == "warn" for f in findings):
        return "warn"
    return "pass"


def size_label(lines: int) -> str:
    if lines < 30:
        return "size/XS"
    if lines < 150:
        return "size/S"
    if lines < 500:
        return "size/M"
    if lines < 1200:
        return "size/L"
    return "size/XL"


def labels_for(findings: list[Finding], st: Stats) -> list[str]:
    labels = [size_label(st.added + st.removed)]
    rules = {f.rule for f in findings}
    if any(r.startswith("sec/") for r in rules):
        labels.append("security")
    if "proc/no-tests" in rules:
        labels.append("needs-tests")
    if any(r.startswith("ci/") for r in rules):
        labels.append("ci")
    return labels


def issue_signals(title: str, body: str) -> list[Finding]:
    """Cheap triage for issues: what a maintainer would have to ask for."""
    text = f"{title}\n{body or ''}"
    out: list[Finding] = []
    if len(text.strip()) < 80:
        out.append(Finding("warn", "-", "body is too short to reproduce anything", "issue/empty"))
    if not re.search(r"(?i)step|repro|expected|actual|version|error", text):
        out.append(Finding("warn", "-", "no reproduction steps", "issue/no-repro"))
    if re.search(r"(?i)(it doesn'?t work|not working|broken|error)$", text.strip()):
        out.append(Finding("nit", "-", "no error message quoted", "issue/no-error"))
    fenced = "```" in text
    if not fenced and re.search(r"(?i)error|exception|traceback", text):
        out.append(Finding("nit", "-", "paste the error inside a code block", "issue/no-codeblock"))
    stack = re.search(r"(?im)^\s*at\s+\S+\(|traceback \(most recent", text)
    if stack and not re.search(r"(?i)version|python|node", text):
        out.append(Finding("nit", "-", "trace attached but no runtime version", "issue/no-version"))
    return out


def issue_labels(title: str, body: str) -> list[str]:
    text = f"{title} {body or ''}".lower()
    labels = []
    if re.search(r"\b(crash|traceback|error|bug|broken|fails?)\b", text):
        labels.append("bug")
    if re.search(r"\b(add|support|feature|would be nice|enhancement|request)\b", text):
        labels.append("enhancement")
    if re.search(r"\b(docs?|readme|typo|documentation)\b", text):
        labels.append("documentation")
    if re.search(r"\b(security|vulnerab|cve|xss|injection|leak)\b", text):
        labels.append("security")
    if re.search(r"\?( )*$", title.strip()):
        labels.append("question")
    return labels
