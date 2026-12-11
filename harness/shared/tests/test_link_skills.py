"""link-skills.py, run as the harnesses run it, on a skills tree of its own.

    python3 -m unittest harness/shared/tests/test_link_skills.py -v
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "link-skills.py"


class LinkSkills(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shared = self.tmp / "harness" / "shared"
        shared.mkdir(parents=True)
        self.script = shared / "link-skills.py"
        shutil.copy(SCRIPT, self.script)
        (shared / "skills.conf").write_text("source ../../skills\nexclude gone\n")
        for name in ("alpha", "beta", "gone"):
            d = self.tmp / "skills" / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: the {name} skill\n---\nbody\n")
        self.dest = self.tmp / "dest"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_it(self, *flags):
        r = subprocess.run([sys.executable, str(self.script), str(self.dest), *flags],
                           env={**os.environ, "MU2E_SKILL_SOURCES": ""}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_flat_links_md_files(self):
        self.run_it("--flat")
        link = self.dest / "alpha.md"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), (self.tmp / "skills" / "alpha" / "SKILL.md").resolve())
        self.assertFalse((self.dest / "gone.md").exists())
        self.assertEqual(json.loads((self.dest / ".mu2e-skills").read_text()), ["alpha", "beta"])

    def test_flat_keeps_users_own_file(self):
        self.dest.mkdir()
        (self.dest / "alpha.md").write_text("mine\n")
        out = self.run_it("--flat")
        self.assertFalse((self.dest / "alpha.md").is_symlink())
        self.assertEqual((self.dest / "alpha.md").read_text(), "mine\n")
        self.assertIn("1 of your own kept (alpha)", out)

    def test_flat_removes_link_of_vanished_skill(self):
        self.run_it("--flat")
        beta = self.dest / "beta.md"
        self.assertTrue(beta.is_symlink())
        shutil.rmtree(self.tmp / "skills" / "beta")
        self.run_it("--flat")
        self.assertFalse(beta.exists() or beta.is_symlink())

    def test_flat_replaces_earlier_folder_links(self):
        self.run_it()
        self.assertTrue((self.dest / "alpha").is_symlink())
        self.run_it("--flat")
        self.assertFalse((self.dest / "alpha").exists() or (self.dest / "alpha").is_symlink())
        self.assertTrue((self.dest / "alpha.md").is_symlink())

    def test_flat_keeps_user_replacement_of_linked_skill(self):
        self.run_it("--flat")
        (self.dest / "alpha.md").unlink()
        (self.dest / "alpha.md").write_text("my edit\n")
        self.run_it("--flat")
        self.assertFalse((self.dest / "alpha.md").is_symlink())
        self.assertEqual((self.dest / "alpha.md").read_text(), "my edit\n")

    def test_flat_keeps_real_folder_of_a_linked_name(self):
        self.run_it()
        (self.dest / "alpha").unlink()
        (self.dest / "alpha").mkdir()
        (self.dest / "alpha" / "notes.txt").write_text("keep\n")
        self.run_it("--flat")
        self.assertEqual((self.dest / "alpha" / "notes.txt").read_text(), "keep\n")

    def test_flat_keeps_real_md_after_non_flat_run(self):
        self.run_it()
        (self.dest / "alpha.md").write_text("mine\n")
        self.run_it("--flat")
        self.assertFalse((self.dest / "alpha.md").is_symlink())
        self.assertEqual((self.dest / "alpha.md").read_text(), "mine\n")

    def test_non_flat_unchanged(self):
        self.run_it()
        link = self.dest / "alpha"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), (self.tmp / "skills" / "alpha").resolve())


if __name__ == "__main__":
    unittest.main()
