"""A cwd that differs only by case must keep one identity everywhere.

macOS volumes are usually case-insensitive; ``realpath`` keeps the caller's
case while child processes report the on-disk case. Case-only tests skip on
case-sensitive volumes; identity and fallback tests run everywhere.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import claude_task as ct
import delegate_ownership


class CwdCaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(ct.validate_cwd(temp.name))
        self.cwd = self.root / "work"
        (self.cwd / "sub").mkdir(parents=True)
        (self.cwd / "input.txt").write_text("x", encoding="utf-8")
        self.other = self.root / "work-other"
        self.other.mkdir()

    def alias(self, path):
        alias = path.parent / path.name.upper()
        if not alias.exists():
            self.skipTest("volume is case-sensitive")
        return alias

    def test_same_directory_rejects_other_relative_and_missing_paths(self):
        cwd = str(self.cwd)
        self.assertTrue(ct.same_directory(cwd, cwd))
        self.assertFalse(ct.same_directory(str(self.other), cwd))
        self.assertFalse(ct.same_directory(os.path.join(cwd, "missing", ".."), cwd))
        self.assertFalse(ct.same_directory(".", cwd))
        self.assertFalse(ct.same_directory("", cwd))
        self.assertFalse(ct.same_directory(None, cwd))
        self.assertFalse(ct.same_directory(cwd + "\0", cwd))
        self.assertFalse(ct.same_directory(cwd, 3))

    def test_same_directory_accepts_symlink_and_case_alias(self):
        link = self.root / "link"
        link.symlink_to(self.cwd)
        self.assertTrue(ct.same_directory(str(link), str(self.cwd)))
        self.assertTrue(ct.same_directory(str(self.alias(self.cwd)), str(self.cwd)))

    def test_canonical_dir_falls_back_on_unusable_answers(self):
        real = str(self.cwd)
        if not hasattr(ct.fcntl, "F_GETPATH"):
            self.assertEqual(ct.canonical_dir(real), real)
            return
        for answer in (b".\0", b"\0", b"relative\0", str(self.other).encode() + b"\0", "text", None):
            with self.subTest(answer=answer), patch.object(ct.fcntl, "fcntl", return_value=answer):
                self.assertEqual(ct.canonical_dir(real), real)
        with patch.object(ct.fcntl, "fcntl", side_effect=OSError):
            self.assertEqual(ct.canonical_dir(real), real)
        self.assertEqual(ct.canonical_dir(str(self.root / "missing")), str(self.root / "missing"))

    def test_lock_conflict_spans_old_and_new_key_case(self):
        alias = self.alias(self.cwd)
        old, new = "path:" + str(alias), "path:" + ct.validate_cwd(str(alias))
        self.assertNotEqual(old, new)
        self.assertTrue(delegate_ownership.keys_conflict(old, new))
        self.assertTrue(delegate_ownership.keys_conflict(old, "path:" + str(self.cwd / "sub")))
        self.assertFalse(delegate_ownership.keys_conflict(old, "path:" + str(self.other)))

    def test_lock_conflict_without_case_difference_is_unchanged(self):
        key = "path:" + str(self.cwd)
        self.assertTrue(delegate_ownership.keys_conflict(key, key))
        self.assertTrue(delegate_ownership.keys_conflict(key, "path:" + str(self.cwd / "sub")))
        self.assertFalse(delegate_ownership.keys_conflict(key, "path:" + str(self.other)))

    def test_required_file_in_case_alias_of_cwd_stays_in_scope(self):
        alias = self.alias(self.cwd)
        cwd = ct.validate_cwd(str(alias))
        roots, required = ct.read_access(cwd, [], [str(alias / "input.txt")])
        self.assertEqual((roots, len(required)), ([], 1))
        # An old job saved the caller's spelling; its own files and dirs still match.
        roots, required = ct.read_access(str(alias), [str(self.cwd)], [str(self.cwd / "input.txt")])
        self.assertEqual((roots, len(required)), ([], 1))

    def test_required_file_outside_scope_still_refused(self):
        (self.other / "secret.txt").write_text("y", encoding="utf-8")
        with self.assertRaises(ct.CliError) as err:
            ct.read_access(str(self.cwd), [], [str(self.other / "secret.txt")])
        self.assertEqual(err.exception.code, "required_file_outside_scope")


if __name__ == "__main__":
    unittest.main()
