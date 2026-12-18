"""Safety and behavior of exact C declaration anchors."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import workspace
from experiments import test_patching as previous
from agent.patching import normalize

FIRST = "static int first(int a,\n                 int b)\n{\n\twork();\n\treturn a + b;\n}\n"
SECOND = FIRST.replace("first(", "second(")
SOURCE = FIRST + SECOND
CHANGE = "@@\n-\twork();\n+\tcheck();\n"
RETURN = "@@\n-\treturn a + b;\n+\treturn a - b;\n"


def declaration(function=FIRST, lines=1):
    return "@@\n" + "".join(" " + line for line in function.splitlines(True)[:lines])


def update(content, path="test.c"):
    return f"*** Begin Patch\n*** Update File: {path}\n{content}*** End Patch\n"


class DeclarationTests(unittest.TestCase):
    def reject(self, changes, source=SOURCE, *, path="test.c"):
        for strict in (False, True):
            with self.subTest(strict=strict, change=changes[:60]), self.assertRaises(ValueError):
                normalize(update(changes, path), lambda _: source, check_positions=strict)

    def test_first_line_full_signature_or_signature_and_brace(self):
        for function in (FIRST, SECOND):
            for length in (1, 2, 3):
                for path in ("test.c", "include/test.h"):
                    reader = Mock(return_value=SOURCE)
                    change = update(declaration(function, length) + CHANGE, path)
                    data = normalize(change, reader)
                    reader.assert_called_once_with(path)
                    self.assertEqual(data, normalize(change, reader, check_positions=True))
                    self.assertEqual(data, normalize(update(CHANGE.replace("@@", "@@ function " +
                        ("first" if function == FIRST else "second")), path), reader))

    def test_multi_hunk_delta_real_git_and_unrelated_function_unchanged(self):
        insert = "@@\n \twork();\n+\tverify();\n"
        data, files = normalize(update(declaration() + insert + RETURN), lambda _: SOURCE)
        self.assertIn(b"@@ -5,1 +6,1 @@", data)
        self.assertEqual(files, ["test.c"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.c"
            path.write_text(SOURCE)
            subprocess.run(["git", "apply", "--unidiff-zero", "-"], cwd=tmp, input=data, check=True)
            self.assertEqual(path.read_text(), FIRST.replace("work();", "work();\n\tverify();")
                             .replace("a + b", "a - b") + SECOND)

    def test_new_declaration_can_advance_to_next_function(self):
        edit = declaration() + CHANGE + declaration(SECOND) + RETURN
        data, _ = normalize(update(edit), lambda _: SOURCE)
        self.assertIn(b"@@ -4,1 +4,1 @@", data)
        self.assertIn(b"@@ -11,1 +11,1 @@", data)

    def test_comments_and_quoted_braces_do_not_move_boundaries(self):
        source = FIRST.replace("work();", 'log("}"); /* { */\n\twork();') + SECOND
        data, _ = normalize(update(declaration() + CHANGE), lambda _: source)
        self.assertIn(b"@@ -5,1 +5,1 @@", data)

    def test_signature_and_every_context_line_must_be_exact(self):
        for bad in (declaration().replace("first", "absent"),
                    declaration().replace("static ", "static  "),
                    declaration(lines=2).replace("int b", "int c"),
                    declaration(lines=3).replace(" {", "  {"),
                    declaration(lines=4)):
            self.reject(bad + CHANGE)
        for bad in (CHANGE.replace("\t", "    "), CHANGE.replace("work();", "work(); "),
                    "@@\n \twork();\n \treturn a+b;\n+\tverify();\n"):
            self.reject(declaration() + bad)

    def test_malformed_anchor_or_no_actual_change(self):
        for bad in (declaration(), "@@\n", "@@\n \n", "@@\n \twork();\n",
                    "@@\n \tif (ok) {\n", "@@\n static int first(void);\n"):
            self.reject(bad)
        for suffix in ("@@\n", "@@\n \twork();\n", declaration(SECOND) + CHANGE,
                       "@@\n+\twork();\n", "@@\n-\twork();\n+\twork();\n",
                       "@@\n }\n+\twork();\n", "@@\n \twork();\n@@\n-\treturn a + b;\n"):
            self.reject(declaration() + suffix)
        self.reject("@@\n \tif (ok) {\n" + CHANGE,
                    FIRST.replace("\twork();", "\tif (ok) {\n\twork();\n\t}"))

    def test_prototypes_duplicates_comments_and_conditionals(self):
        for source in (FIRST + FIRST, FIRST + FIRST.replace("static int", "int"),
                       "static int first(int a, int b) { return 3; }\n" + SOURCE,
                       SOURCE + "int first(void) { return 3; }\n",
                       FIRST.replace("int b)\n{", "int b);\n{") + SECOND,
                       "/*\n" + FIRST + "*/\n" + SECOND,
                       "// continued \\\n" + SOURCE,
                       "#if 0\n" + FIRST + "#endif\n" + SECOND,
                       FIRST.replace("\twork();", "#if ENABLED\n\twork();\n#endif"),
                       FIRST.replace("\twork();", "\twork();\n\twork();"),
                       FIRST.replace("\twork();", "\tif (flag) {\n\twork();"),
                       FIRST.rstrip("}\n") + "\n" + SECOND):
            self.reject(declaration() + CHANGE, source)

    def test_anchor_stays_in_effect_and_cannot_cross_scope(self):
        source = FIRST + SECOND.replace("work();", "other();")
        other = CHANGE.replace("work();", "other();")
        self.reject(declaration() + other, source)
        self.reject(declaration() + CHANGE + other, source)
        self.reject(declaration() + CHANGE + other.replace("@@", "@@ function second"), source)
        self.reject(declaration() + CHANGE + other.replace("@@", "@@ -10,1 +10,1 @@"), source)
        self.reject(declaration() + CHANGE + "*** End of File\n")
        for body in ("@@\n \treturn a + b;\n }\n+outside();\n",
                     "@@\n-\twork();\n+}\n+void outside(void) {\n",
                     "@@\n-\twork();\n+/*\n",
                     "@@\n \treturn a + b;\n-}\n+} /* moved */\n"):
            self.reject(declaration() + body)

    def test_reordering_never_applies_to_declaration_requests(self):
        for body in (declaration() + RETURN + CHANGE, declaration() + CHANGE * 2,
                     declaration(SECOND) + CHANGE + declaration() + RETURN,
                     declaration() + CHANGE + declaration() + RETURN,
                     RETURN + CHANGE + declaration(SECOND) + RETURN.replace("a + b", "a * b")):
            self.reject(body, FIRST + SECOND.replace("work();", "other();").replace("a + b", "a * b"))
        self.reject(declaration(SECOND) + CHANGE + declaration() + RETURN)
        self.reject(declaration() + RETURN + CHANGE, FIRST)
        self.reject(RETURN + CHANGE + declaration(SECOND) + RETURN, FIRST + SECOND)

    def test_codex_update_only_and_preserved_path_validation(self):
        body = declaration() + CHANGE
        for path in ("script.py", "demo.txt", "Makefile"):
            self.reject(body, path=path)
        for bad in (update(body).replace("*** Update", "*** Add"),
                    update(body).removeprefix("*** Begin Patch\n"),
                    update(body).replace("*** Update File: test.c", "--- a/test.c\n+++ b/test.c"),
                    update(body).replace("@@\n static", "@@ -1,1 +1,1 @@\n static"),
                    update(body).removesuffix("*** End Patch\n")):
            with self.assertRaises(ValueError):
                normalize(bad, lambda _: SOURCE)
        for path in ("../test.c", "/etc/test.c", ".git/test.c", "fs/.env/key.h"):
            read = Mock(return_value=SOURCE)
            with self.assertRaises(ValueError):
                normalize(update(body, path), read)
            read.assert_not_called()

    def test_no_git_apply_on_invalid_second_file(self):
        ws = previous.workspace(SOURCE)
        edit = declaration() + CHANGE + "*** Update File: another.c\n"
        edit += declaration(SECOND) + RETURN + CHANGE
        with patch.object(workspace, "normalize", normalize), self.assertRaises(ValueError):
            ws.apply_patch(update(edit))
        ws.patch_git.assert_not_called()
        self.reject(declaration() + CHANGE + "*** Update File: test.c\n" + declaration(SECOND) + CHANGE)

    def test_ambiguity_identifies_sites_without_echoing_source(self):
        with self.assertRaisesRegex(ValueError, "ambiguous context") as caught:
            normalize(update(CHANGE), lambda _: SOURCE)
        self.assertIn("lines 4 and 10", str(caught.exception))
        self.assertIn("@@ function NAME", str(caught.exception))
        self.assertNotIn("work();", str(caught.exception))
