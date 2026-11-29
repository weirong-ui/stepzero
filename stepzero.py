#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stepzero: 检查 README 里照着敲的第一步是不是已经失效。

纯标准库，Python 3.9+。不执行任何命令，只做静态检查。
把仓库根目录传进来，扫 Markdown 代码块，输出文本、GitHub annotations 或 JSON。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shlex
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

VERSION = "0.2.0"

RULES = {
    "missing-path": "代码块里引用的仓库内文件或目录不存在",
    "no-makefile": "用了 make，但仓库里没有 Makefile",
    "placeholder": "代码块里还有没替换的占位符",
    "number-mismatch": "同一个指标在文档里出现了不同的数字",
}

SHELL_LANGS = {
    "bash", "sh", "shell", "zsh", "fish", "ksh", "console", "terminal",
    "powershell", "pwsh", "ps1", "cmd", "bat", "dos",
}
CONSOLE_LANGS = {"console", "terminal"}

DEFAULT_GLOBS = ["README*.md", "readme*.md", "CONTRIBUTING*.md", "docs/**/*.md"]

PATH_EXT = (
    ".py", ".sh", ".bash", ".zsh", ".yaml", ".yml", ".json", ".toml",
    ".ini", ".cfg", ".conf", ".md", ".mdx", ".go", ".js", ".ts", ".tsx",
    ".jsx", ".tf", ".sql", ".xml", ".properties", ".env", ".csv", ".lock",
    ".proto", ".rb", ".rs", ".java", ".c", ".h", ".cpp", ".php", ".ps1",
    ".bat", ".cmd", ".mk", ".gradle", ".groovy", ".kt", ".swift", ".ipynb",
    ".svg", ".png", ".jpg", ".jpeg", ".gif", ".pem", ".crt", ".key",
)
KNOWN_FILES = {
    "makefile", "gnumakefile", "dockerfile", "docker-compose.yml",
    "docker-compose.yaml", "compose.yml", "compose.yaml", "go.mod", "go.sum",
    "package.json", "pyproject.toml", "setup.py", "cargo.toml", "gradlew",
    "mvnw", "readme.md", "license", ".env", ".gitignore", "vagrantfile",
    "procfile", "chart.yaml", "values.yaml", "kustomization.yaml",
    "taskfile.yml", "justfile", "cmakelists.txt",
}

# 这些选项后面跟的是输入路径，必须存在
PATH_VALUE_OPTS = {
    "-f", "--file", "--filename", "--config", "--config-file",
    "--values", "-C", "--kubeconfig", "--manifest", "--chart",
    "--input", "--path", "--dir", "--directory", "--script",
    "--template", "--env-file", "--compose-file", "--from-file",
    "-r", "--requirement", "--requirements",
}
# 这些选项后面跟的是产物，本来就不该存在
OUTPUT_OPTS = {"-o", "--output", "--out", "-O", "--outfile", ">", ">>"}
# 管道之后多半是输出处理，不再查路径
PIPE_TOKENS = {"|", "||", ">", ">>", "tee"}

PLACEHOLDER_RE = re.compile(
    r"<[^<>\s]+>|YOUR_[A-Z0-9_]+|CHANGE_?ME|REPLACE_?ME|"
    r"path/to/|\bTODO\b|\bFIXME\b",
    re.IGNORECASE,
)

NUM = r"(\d+(?:\.\d+)?)"
METRIC_PATTERNS = {
    "cases": re.compile(
        NUM + r"\s*(?:个|条)?\s*(?:测试用例?|用例(?:数)?|测试(?:数)?|"
        r"tests?(?:\s+(?:passed|passing|total))?|test\s*cases?|cases?)",
        re.IGNORECASE,
    ),
    "ports": re.compile(
        r"(?:端口|port)\s*(?:是|为|号|:|：|=)?\s*" + NUM, re.IGNORECASE
    ),
    "coverage": re.compile(
        NUM + r"\s*%\s*(?:的)?\s*(?:覆盖率|coverage)|"
        r"(?:覆盖率|coverage)[^0-9%\n]{0,10}" + NUM + r"\s*%",
        re.IGNORECASE,
    ),
    "replicas": re.compile(
        NUM + r"\s*(?:个)?\s*(?:副本|replicas?|instances?)", re.IGNORECASE
    ),
    "nodes": re.compile(
        NUM + r"\s*(?:个)?\s*(?:节点|nodes?)", re.IGNORECASE
    ),
}

FENCE_OPEN = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*(.*)$")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class Finding:
    rule: str
    severity: str
    file: str
    line: int
    title: str
    detail: str
    fix: str
    # 汇总型规则（如 number-mismatch）会涉及多处位置，用于按改动行过滤
    sources: List[List] = field(default_factory=list)


def code_blocks(text: str) -> Iterable[Tuple[str, List[Tuple[int, str]]]]:
    """产出 (语言, [(行号, 原文)])。行号从 1 开始。"""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = FENCE_OPEN.match(lines[i])
        if not m:
            i += 1
            continue
        marker = re.escape(m.group(1)[0])
        width = len(m.group(1))
        info = m.group(2).strip()
        lang = info.split()[0].lower() if info else ""
        close = re.compile(r"^\s{0,3}" + marker + r"{%d,}\s*$" % width)
        i += 1
        buf: List[Tuple[int, str]] = []
        while i < len(lines):
            if close.match(lines[i]):
                i += 1
                break
            buf.append((i + 1, lines[i]))
            i += 1
        yield lang, buf


def tokenize(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("$ "):
        s = s[2:].strip()
    elif s.startswith("$"):
        s = s[1:].strip()
    if not s or s.startswith("#"):
        return []
    try:
        return shlex.split(s, comments=True, posix=True)
    except ValueError:
        return s.split()


def skip_as_path(tok: str) -> bool:
    if not tok:
        return True
    if "://" in tok or tok.startswith(("git@", "http:", "https:", "ftp://")):
        return True
    if tok.startswith(("$", "~", "<")) or "${" in tok or "$(" in tok:
        return True
    if any(ch in tok for ch in "*?["):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", tok):
        return True
    if tok.startswith("/"):
        return True
    if ":" in tok:  # -v /host:/app 或 image:tag
        return True
    if tok in (".", "..", "-", "&", "&&", ";"):
        return True
    if tok.endswith("...") or tok in ("./...", "..."):
        return True
    return False


def is_path_candidate(tok: str, forced: bool = False) -> bool:
    if skip_as_path(tok):
        return False
    if forced:
        return True
    if tok.startswith("-"):
        return False
    low = tok.lower()
    if low in KNOWN_FILES:
        return True
    if low.endswith(PATH_EXT):
        return True
    if tok.startswith(("./", "../")):
        return True
    if "/" in tok or "\\" in tok:
        return True
    return False


def resolve_inside(root: Path, tok: str):
    """把相对路径解析到仓库内。越界或无法解析返回 None。"""
    try:
        p = (root / tok).resolve()
        p.relative_to(root.resolve())
    except (ValueError, OSError):
        return None
    return p


def is_placeholder(tok: str) -> bool:
    return bool(PLACEHOLDER_RE.search(tok))


def inspect_tokens(root: Path, toks: Sequence[str]):
    """返回 (缺失路径列表, 占位符列表, 是否用了 make)。"""
    missing: List[Tuple[str, Path]] = []
    placeholders: List[str] = []
    uses_make = bool(toks) and toks[0].lower() in ("make", "gmake")

    if len(toks) >= 2 and toks[0].lower() in ("cd", "pushd"):
        target = toks[1]
        if not skip_as_path(target):
            p = resolve_inside(root, target)
            if p is not None and not p.exists():
                missing.append((target, p))

    i = 0
    while i < len(toks):
        tok = toks[i]
        if tok in PIPE_TOKENS:
            break
        if tok in OUTPUT_OPTS:
            i += 2
            continue
        if is_placeholder(tok):
            if tok not in placeholders:
                placeholders.append(tok)
            i += 1
            continue
        forced = i > 0 and toks[i - 1] in PATH_VALUE_OPTS
        if is_path_candidate(tok, forced):
            p = resolve_inside(root, tok)
            if p is not None and not p.exists() and (tok, p) not in missing:
                missing.append((tok, p))
        i += 1
    return missing, placeholders, uses_make


def extract_metrics(line: str):
    for key, pat in METRIC_PATTERNS.items():
        for m in pat.finditer(line):
            val = next((g for g in m.groups() if g not in (None, "")), None)
            if val:
                yield key, val, m.group(0).strip()


def load_ignore(root: Path, extra: Sequence[str]) -> List[str]:
    patterns: List[str] = list(extra)
    f = root / ".stepzeroignore"
    if f.exists():
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                patterns.append(line)
    return patterns


def ignored(rel: str, rule: str, patterns: Sequence[str]) -> bool:
    norm = rel.replace("\\", "/")
    for p in patterns:
        if p.startswith("rule:"):
            if p[5:].strip() == rule:
                return True
            continue
        if fnmatch.fnmatch(norm, p.replace("\\", "/")):
            return True
    return False


def added_lines_from_patch(patch: str):
    """从 unified diff 的 patch 文本里取出新增行的行号。"""
    if not patch:
        return set()
    lines = set()
    current = None
    for raw in patch.splitlines():
        hunk = HUNK_RE.match(raw)
        if hunk:
            current = int(hunk.group(1))
            continue
        if current is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            lines.add(current)
            current += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            continue
        elif raw.startswith("\\"):
            continue
        else:
            current += 1
    return lines


def parse_pr_files(payload):
    """读 GitHub /pulls/{n}/files 的响应，返回 {文档路径: 新增行号集合}。"""
    if isinstance(payload, dict):
        items = payload.get("files")
    else:
        items = payload
    if not isinstance(items, list):
        raise ValueError("不是 PR files 数组")
    out = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = (item.get("filename") or "").replace("\\", "/")
        if not name.lower().endswith((".md", ".markdown", ".mdx")):
            continue
        lines = added_lines_from_patch(item.get("patch") or "")
        if lines:
            out.setdefault(name, set()).update(lines)
    return out


def parse_unified_diff(text):
    """读 git diff --unified=0 的输出，返回 {文档路径: 新增行号集合}。"""
    out = {}
    current = None
    buf = []

    def flush():
        if current and buf:
            lines = added_lines_from_patch("\n".join(buf))
            if lines:
                out.setdefault(current.replace("\\", "/"), set()).update(lines)

    skip_prefixes = (
        "--- ", "index ", "new file", "deleted file", "similarity ",
        "rename ", "old mode", "new mode", "Binary ",
    )
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            flush()
            current, buf = None, []
            continue
        if raw.startswith("+++ "):
            name = raw[4:].strip()
            current = None if name == "/dev/null" else (
                name[2:] if name.startswith("b/") else name)
            continue
        if raw.startswith(skip_prefixes):
            continue
        buf.append(raw)
    flush()
    return out


def load_changed_lines(path):
    """读 {"路径": [行号, ...]} 的 JSON。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {
        str(k).replace("\\", "/"): {int(n) for n in v}
        for k, v in data.items()
    }


def filter_changed(findings, changed):
    """只保留落在改动行上的 finding，返回 (保留的, 隐藏数)。"""
    if changed is None:
        return findings, 0
    kept = []
    for f in findings:
        locations = f.sources or [[f.file, f.line]]
        for name, line in locations:
            key = str(name).replace("\\", "/")
            if key in changed and int(line) in changed[key]:
                kept.append(f)
                break
    return kept, len(findings) - len(kept)


def collect_files(root: Path, globs: Sequence[str]) -> List[Tuple[str, Path]]:
    found: Dict[str, Path] = {}
    for g in globs:
        try:
            matches = root.glob(g)
        except (ValueError, OSError):
            continue
        for p in matches:
            if not p.is_file() or p.suffix.lower() not in (".md", ".markdown", ".mdx"):
                continue
            rel = p.relative_to(root).as_posix()
            parts = set(rel.split("/"))
            if parts & {".git", "node_modules", "vendor", ".venv", "__pycache__"}:
                continue
            found.setdefault(rel, p)
    return sorted(found.items())


def scan(root: Path, globs, enabled, all_blocks, ignore_patterns):
    findings: List[Finding] = []
    metrics = defaultdict(list)
    files = collect_files(root, globs)

    for rel, path in files:
        if ignored(rel, "", ignore_patterns):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        makefile_seen = False
        has_makefile = any(
            (root / name).exists()
            for name in ("Makefile", "makefile", "GNUmakefile")
        )

        for lang, block in code_blocks(text):
            if not all_blocks and lang not in SHELL_LANGS:
                continue
            console = lang in CONSOLE_LANGS
            for lineno, raw in block:
                if console and not raw.lstrip().startswith("$"):
                    continue
                toks = tokenize(raw)
                if not toks:
                    continue
                missing, placeholders, uses_make = inspect_tokens(root, toks)

                if "missing-path" in enabled:
                    for tok, _ in missing:
                        findings.append(Finding(
                            rule="missing-path", severity="error",
                            file=rel, line=lineno,
                            title="代码块里引用的路径不存在",
                            detail="写了 `%s`，在仓库里找不到。" % tok,
                            fix="改掉路径，或者把文件补回来。",
                        ))
                if "placeholder" in enabled:
                    for tok in placeholders:
                        findings.append(Finding(
                            rule="placeholder", severity="warning",
                            file=rel, line=lineno,
                            title="代码块里还有占位符",
                            detail="`%s` 看起来是模板里没替换干净的内容。" % tok,
                            fix="换成真实值，或在这行加 .stepzeroignore。",
                        ))
                if "no-makefile" in enabled and uses_make and not has_makefile \
                        and not makefile_seen:
                    makefile_seen = True
                    findings.append(Finding(
                        rule="no-makefile", severity="error",
                        file=rel, line=lineno,
                        title="用了 make，但仓库里没有 Makefile",
                        detail="README 让人跑 `%s`，仓库根目录找不到 Makefile。"
                               % " ".join(toks[:4]),
                        fix="补 Makefile，或者把命令换成实际能跑的那条。",
                    ))

        if "number-mismatch" in enabled:
            for lineno, raw in enumerate(text.splitlines(), 1):
                for key, val, snippet in extract_metrics(raw):
                    metrics[key].append((val, rel, lineno, snippet))

    if "number-mismatch" in enabled:
        for key, occ in sorted(metrics.items()):
            # 同一行出现两个值多半是「3 到 5 个」这类范围，整行不参与比较
            per_line = defaultdict(set)
            for v, f, l, _ in occ:
                per_line[(f, l)].add(v)
            occ = [o for o in occ if len(per_line[(o[1], o[2])]) == 1]
            vals = sorted({v for v, _, _, _ in occ})
            if len(vals) < 2:
                continue
            locs = "；".join(
                "%s:%d 写 %s" % (f, l, v) for v, f, l, _ in occ[:6]
            )
            findings.append(Finding(
                rule="number-mismatch", severity="warning",
                file=occ[0][1], line=occ[0][2],
                title="同一个指标写了不同的数字",
                detail="%s 出现 %s。%s" % (key, "、".join(vals), locs),
                fix="确认哪个是当前的，把其余的改掉。",
                sources=[[f, l] for _, f, l, _ in occ],
            ))

    findings = [
        f for f in findings if not ignored(f.file, f.rule, ignore_patterns)
    ]
    findings.sort(key=lambda f: (f.file, f.line, f.rule))
    return findings, len(files)


def gh_escape(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def gh_prop(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A") \
        .replace(":", "%3A").replace(",", "%2C")


def print_text(findings, nfiles, hidden=0) -> None:
    if not findings:
        print("stepzero: 扫了 %d 个文档，没有发现问题。" % nfiles)
        if hidden:
            print("       另有 %d 处历史问题未报（只查本次改动行）。" % hidden)
        return
    for f in findings:
        print("[%s] %s:%d  %s" % (f.severity, f.file, f.line, f.title))
        print("       %s" % f.detail)
        print("       改法：%s" % f.fix)
    errs = sum(1 for f in findings if f.severity == "error")
    warns = len(findings) - errs
    print("stepzero: 扫了 %d 个文档，%d 处会挡住访客，%d 处留意。"
          % (nfiles, errs, warns))
    if hidden:
        print("       另有 %d 处历史问题未报（只查本次改动行）。" % hidden)


def print_github(findings, nfiles, hidden=0) -> None:
    for f in findings:
        msg = gh_escape("%s %s 改法：%s" % (f.title, f.detail, f.fix))
        print("::%s file=%s,line=%d,title=stepzero/%s::%s"
              % (f.severity, gh_prop(f.file), f.line, f.rule, msg))
    errs = sum(1 for f in findings if f.severity == "error")
    suffix = "，另有 %d 处历史问题未报" % hidden if hidden else ""
    print("::notice::stepzero 扫了 %d 个文档，%d 处错误，%d 处留意%s"
          % (nfiles, errs, len(findings) - errs, suffix))


def print_json(findings, nfiles, hidden=0) -> None:
    print(json.dumps(
        {"version": VERSION, "files": nfiles, "hidden": hidden,
         "findings": [asdict(f) for f in findings]},
        ensure_ascii=False, indent=2,
    ))


def decide(findings, fail_on: str) -> int:
    if fail_on == "never":
        return 0
    if fail_on == "warning":
        return 1 if findings else 0
    return 1 if any(f.severity == "error" for f in findings) else 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="stepzero",
        description="检查 README 里照着敲的第一步是不是已经失效。",
    )
    p.add_argument("root", nargs="?", default=".", help="仓库根目录，默认当前目录")
    p.add_argument("--files", action="append", default=None,
                   help="Markdown glob，可重复；默认 README*.md、CONTRIBUTING*.md、docs/**/*.md")
    p.add_argument("--format", choices=("text", "github", "json"), default="text")
    p.add_argument("--fail-on", choices=("error", "warning", "never"), default="error")
    p.add_argument("--enable", default="", help="只启用这些规则，逗号分隔")
    p.add_argument("--disable", default="", help="关掉这些规则，逗号分隔")
    p.add_argument("--ignore", action="append", default=[],
                   help="忽略的路径 glob，可重复")
    p.add_argument("--pr-files", default=None,
                   help="GitHub /pulls/{n}/files 的 JSON，只报本次 PR 新增行上的问题")
    p.add_argument("--diff-file", default=None,
                   help="git diff --unified=0 的输出，只报本次改动新增行上的问题")
    p.add_argument("--changed-lines", default=None,
                   help='JSON 文件，格式 {"路径": [行号, ...]}，只报这些行上的问题')
    p.add_argument("--all-blocks", action="store_true",
                   help="连没有语言标注的代码块也扫（误报会变多）")
    p.add_argument("--list-rules", action="store_true")
    p.add_argument("--version", action="version", version="stepzero " + VERSION)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.list_rules:
        for k, v in RULES.items():
            print("%-18s %s" % (k, v))
        return 0

    root = Path(args.root).resolve()
    if not root.is_dir():
        print("stepzero: 目录不存在：%s" % root, file=sys.stderr)
        return 2

    globs = args.files or DEFAULT_GLOBS
    enabled = {r.strip() for r in args.enable.split(",") if r.strip()} \
        or set(RULES)
    for r in args.disable.split(","):
        enabled.discard(r.strip())
    unknown = enabled - set(RULES)
    if unknown:
        print("stepzero: 不认识这些规则：%s" % ", ".join(sorted(unknown)),
              file=sys.stderr)
        return 2

    patterns = load_ignore(root, args.ignore)
    findings, nfiles = scan(root, globs, enabled, args.all_blocks, patterns)

    changed = None
    for source, loader in (
        (args.pr_files, lambda p: parse_pr_files(
            json.loads(Path(p).read_text(encoding="utf-8")))),
        (args.diff_file, lambda p: parse_unified_diff(
            Path(p).read_text(encoding="utf-8", errors="replace"))),
        (args.changed_lines, load_changed_lines),
    ):
        if not source:
            continue
        try:
            extra = loader(source)
        except (OSError, ValueError, TypeError) as exc:
            print("stepzero: 读不了改动行输入：%s" % exc, file=sys.stderr)
            return 2
        if changed is None:
            changed = {}
        for name, lines in extra.items():
            changed.setdefault(name.replace("\\", "/"), set()).update(lines)

    findings, hidden = filter_changed(findings, changed)

    if args.format == "github":
        print_github(findings, nfiles, hidden)
    elif args.format == "json":
        print_json(findings, nfiles, hidden)
    else:
        print_text(findings, nfiles, hidden)
    return decide(findings, args.fail_on)


if __name__ == "__main__":
    sys.exit(main())
