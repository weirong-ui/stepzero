# -*- coding: utf-8 -*-
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import stepzero  # noqa: E402


class TmpRepo:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def close(self):
        self.tmp.cleanup()


class CodeBlockTests(unittest.TestCase):
    def test_lang_and_line_numbers(self):
        text = "# t\n\n```bash\ncd docs\npython scripts/a.py\n```\n\ntext\n"
        blocks = list(stepzero.code_blocks(text))
        self.assertEqual(len(blocks), 1)
        lang, buf = blocks[0]
        self.assertEqual(lang, "bash")
        self.assertEqual([n for n, _ in buf], [4, 5])

    def test_tilde_fence(self):
        text = "~~~console\n$ make build\noutput\n~~~\n"
        blocks = list(stepzero.code_blocks(text))
        self.assertEqual(blocks[0][0], "console")
        self.assertEqual(len(blocks[0][1]), 2)

    def test_unlabeled_block_skipped_by_default(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```\npython nowhere.py\n```\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            self.assertEqual(findings, [])
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), True, [])
            self.assertEqual(len(findings), 1)
        finally:
            r.close()


class PathTests(unittest.TestCase):
    def test_skip_patterns(self):
        for tok in ["https://x.com/a.yaml", "$(pwd):/app", "image:latest",
                    "./...", "/etc/hosts", "*.yaml", "${HOME}/f.yml",
                    "C:\\tmp\\a.yml", "."]:
            self.assertTrue(stepzero.skip_as_path(tok), tok)

    def test_candidates(self):
        for tok in ["deploy/app.yaml", "scripts/a.py", "./gradlew",
                    "Makefile", "go.mod"]:
            self.assertTrue(stepzero.is_path_candidate(tok), tok)
        for tok in ["install", "build", "npm", "pytest", "-f"]:
            self.assertFalse(stepzero.is_path_candidate(tok), tok)

    def test_forced_option_value(self):
        self.assertTrue(stepzero.is_path_candidate("some-name", True))
        self.assertFalse(stepzero.is_path_candidate("some-name", False))

    def test_output_and_pipe_are_not_missing(self):
        r = TmpRepo()
        try:
            r.write("scripts/a.py", "")
            toks = stepzero.tokenize(
                "python scripts/a.py --config configs/x.yaml "
                "-o out.json | tee log.txt")
            missing, ph, make = stepzero.inspect_tokens(r.root, toks)
            self.assertEqual([t for t, _ in missing], ["configs/x.yaml"])
            self.assertEqual(ph, [])
            self.assertFalse(make)
        finally:
            r.close()

    def test_cd_and_make(self):
        r = TmpRepo()
        try:
            missing, _, _ = stepzero.inspect_tokens(
                r.root, stepzero.tokenize("cd docs && npm install"))
            self.assertEqual([t for t, _ in missing], ["docs"])
            _, _, make = stepzero.inspect_tokens(
                r.root, stepzero.tokenize("make build"))
            self.assertTrue(make)
        finally:
            r.close()

    def test_console_prompt_stripped(self):
        toks = stepzero.tokenize("$ python scripts/a.py")
        self.assertEqual(toks[0], "python")


class RuleTests(unittest.TestCase):
    def test_placeholder(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\ncurl -H TOKEN=<YOUR_TOKEN> x\n```\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            self.assertTrue(any(f.rule == "placeholder" for f in findings))
        finally:
            r.close()

    def test_no_makefile(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\nmake build\n```\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            f = [x for x in findings if x.rule == "no-makefile"]
            self.assertEqual(len(f), 1)
            r.write("Makefile", "all:\n\techo ok\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            self.assertFalse(any(x.rule == "no-makefile" for x in findings))
        finally:
            r.close()

    def test_number_mismatch_across_files(self):
        r = TmpRepo()
        try:
            r.write("README.md", "149 个用例全绿。\n")
            r.write("docs/guide.md", "144 个用例全绿。\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            f = [x for x in findings if x.rule == "number-mismatch"]
            self.assertEqual(len(f), 1)
            self.assertIn("144", f[0].detail)
            self.assertIn("149", f[0].detail)
        finally:
            r.close()

    def test_same_number_no_warning(self):
        r = TmpRepo()
        try:
            r.write("README.md", "149 个用例全绿。\n")
            r.write("docs/guide.md", "149 个用例全绿。\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            self.assertEqual(findings, [])
        finally:
            r.close()

    def test_range_on_one_line_is_ignored(self):
        r = TmpRepo()
        try:
            r.write("README.md", "3 个节点起步、最多 5 个节点。\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
            self.assertEqual(findings, [])
        finally:
            r.close()

    def test_ignore_file(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\npython nowhere.py\n```\n")
            r.write(".stepzeroignore", "# demo\nREADME.md\n")
            findings, _ = stepzero.scan(
                r.root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False,
                stepzero.load_ignore(r.root, []))
            self.assertEqual(findings, [])
        finally:
            r.close()


class OutputTests(unittest.TestCase):
    def test_github_annotation(self):
        f = stepzero.Finding("missing-path", "error", "README.md", 3,
                             "标题", "细节\n换行", "改法")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            stepzero.print_github([f], 1)
        s = out.getvalue()
        self.assertIn("::error file=README.md,line=3,title=stepzero/missing-path::", s)
        self.assertIn("%0A", s)
        self.assertIn("::notice::", s)

    def test_json_and_exit_code(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\npython scripts/nope.py\n```\n")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = stepzero.main(
                    [str(r.root), "--format", "json", "--fail-on", "error"])
            self.assertEqual(code, 1)
            data = json.loads(out.getvalue())
            self.assertEqual(data["findings"][0]["rule"], "missing-path")

            with contextlib.redirect_stdout(io.StringIO()):
                never = stepzero.main([str(r.root), "--fail-on", "never"])
                disabled = stepzero.main(
                    [str(r.root), "--disable", "missing-path",
                     "--fail-on", "warning"])
            self.assertEqual(never, 0)
            self.assertEqual(disabled, 0)
        finally:
            r.close()

    def test_fail_on_warning(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\ncurl CHANGE_ME x\n```\n")
            with contextlib.redirect_stdout(io.StringIO()):
                strict = stepzero.main([str(r.root), "--fail-on", "warning"])
                loose = stepzero.main([str(r.root), "--fail-on", "error"])
            self.assertEqual(strict, 1)
            self.assertEqual(loose, 0)
        finally:
            r.close()


class ChangedLinesTests(unittest.TestCase):
    def test_patch_added_lines(self):
        patch = (
            "@@ -1,2 +1,4 @@\n"
            "-old line\n"
            "+new line one\n"
            "+new line two\n"
            " unchanged\n"
            "+third line\n"
            "@@ -20 +21 @@\n"
            "+one more\n"
        )
        self.assertEqual(
            stepzero.added_lines_from_patch(patch), {1, 2, 4, 21})

    def test_parse_pr_files(self):
        payload = [
            {"filename": "README.md",
             "patch": "@@ -3 +3 @@\n-old\n+new\n"},
            {"filename": "src/main.go",
             "patch": "@@ -1 +1,2 @@\n+a\n+b\n"},
            {"filename": "docs/guide.md", "patch": ""},
        ]
        self.assertEqual(
            stepzero.parse_pr_files(payload), {"README.md": {3}})

    def test_parse_unified_diff(self):
        text = (
            "diff --git a/README.md b/README.md\n"
            "index 111..222 100644\n"
            "--- a/README.md\n"
            "+++ b/README.md\n"
            "@@ -5,2 +5,3 @@\n"
            " context\n"
            "-gone\n"
            "+added a\n"
            "+added b\n"
            "diff --git a/docs/guide.md b/docs/guide.md\n"
            "--- a/docs/guide.md\n"
            "+++ b/docs/guide.md\n"
            "@@ -1 +1,2 @@\n"
            "+first\n"
            "+second\n"
        )
        self.assertEqual(stepzero.parse_unified_diff(text), {
            "README.md": {6, 7}, "docs/guide.md": {1, 2},
        })

    def test_filter_changed_uses_all_sources(self):
        f = stepzero.Finding(
            "number-mismatch", "warning", "README.md", 3,
            "标题", "细节", "改法",
            sources=[["README.md", 3], ["docs/guide.md", 9]],
        )
        kept, hidden = stepzero.filter_changed(
            [f], {"docs/guide.md": {9}})
        self.assertEqual(kept, [f])
        self.assertEqual(hidden, 0)
        kept, hidden = stepzero.filter_changed(
            [f], {"docs/guide.md": {8}})
        self.assertEqual(kept, [])
        self.assertEqual(hidden, 1)
        kept, hidden = stepzero.filter_changed([f], None)
        self.assertEqual(kept, [f])
        self.assertEqual(hidden, 0)

    def test_cli_diff_file_hides_history(self):
        r = TmpRepo()
        try:
            r.write("README.md",
                    "```bash\nmake build\npython nowhere.py\n```\n")
            diff = (
                "diff --git a/README.md b/README.md\n"
                "--- a/README.md\n"
                "+++ b/README.md\n"
                "@@ -1,4 +1,5 @@\n"
                "+```bash\n"
                "+make build\n"
                "+python nowhere.py\n"
                "+```\n"
            )
            r.write("pr.diff", diff)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = stepzero.main([
                    str(r.root), "--diff-file", str(r.root / "pr.diff"),
                    "--format", "json", "--fail-on", "never"])
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertEqual(len(data["findings"]), 2)
            self.assertEqual(data["hidden"], 0)

            # 只把新增行 2 算作改动，另一条应被隐藏
            r.write("few.json", json.dumps({"README.md": [2]}))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                stepzero.main([
                    str(r.root), "--changed-lines", str(r.root / "few.json"),
                    "--format", "json", "--fail-on", "never"])
            data = json.loads(out.getvalue())
            self.assertEqual(len(data["findings"]), 1)
            self.assertEqual(data["findings"][0]["rule"], "no-makefile")
            self.assertEqual(data["hidden"], 1)
        finally:
            r.close()

    def test_cli_pr_files(self):
        r = TmpRepo()
        try:
            r.write("README.md", "```bash\npython nowhere.py\n```\n")
            r.write("pr.json", json.dumps([{
                "filename": "README.md",
                "patch": "@@ -1,3 +1,4 @@\n+```bash\n+python nowhere.py\n+```\n",
            }]))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                stepzero.main([
                    str(r.root), "--pr-files", str(r.root / "pr.json"),
                    "--format", "json", "--fail-on", "never"])
            data = json.loads(out.getvalue())
            self.assertEqual(len(data["findings"]), 1)
        finally:
            r.close()

    def test_bad_pr_files_fails_loudly(self):
        r = TmpRepo()
        try:
            r.write("README.md", "ok\n")
            r.write("bad.json", json.dumps({"message": "Not Found"}))
            with contextlib.redirect_stdout(io.StringIO()):
                code = stepzero.main([
                    str(r.root), "--pr-files", str(r.root / "bad.json"),
                    "--fail-on", "never"])
            self.assertEqual(code, 2)
        finally:
            r.close()


class ExampleTests(unittest.TestCase):
    def test_broken_example_hits_all_rules(self):
        root = ROOT / "examples" / "broken"
        findings, nfiles = stepzero.scan(
            root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
        self.assertGreaterEqual(nfiles, 2)
        rules = {f.rule for f in findings}
        self.assertTrue(set(stepzero.RULES).issubset(rules), rules)

    def test_clean_example_has_no_errors(self):
        root = ROOT / "examples" / "clean"
        findings, _ = stepzero.scan(
            root, stepzero.DEFAULT_GLOBS, set(stepzero.RULES), False, [])
        self.assertEqual([f for f in findings if f.severity == "error"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
