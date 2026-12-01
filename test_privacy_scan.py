"""Exercise the actual Git hooks without touching the project history."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parent
SCANNER = ROOT / "scripts" / "privacy_scan.py"
HOOKS = ROOT / ".githooks"
NOREPLY = "331168807+restartnora18-eng@users.noreply.github.com"


def git(directory, *args, check=True):
    return subprocess.run(["git", *args], cwd=directory, capture_output=True,
                          text=True, check=check)


class PrivacyHookTests(unittest.TestCase):
    def configure(self, directory):
        git(directory, "config", "user.name", "miaomiao-trading")
        git(directory, "config", "user.email", NOREPLY)
        git(directory, "config", "user.useConfigOnly", "true")

    def test_pre_commit_blocks_synthetic_secret(self):
        with TemporaryDirectory() as directory:
            git(directory, "init", "-q")
            self.configure(directory)
            git(directory, "config", "core.hooksPath", str(HOOKS))
            Path(directory, "candidate.txt").write_text("api_key = '" + "A" * 32 + "'\n")
            git(directory, "add", "candidate.txt")
            result = git(directory, "commit", "-m", "synthetic test", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("隐私检查阻止", result.stderr)
            self.assertFalse(git(directory, "rev-parse", "HEAD", check=False).returncode == 0)

    def test_pre_commit_blocks_non_anonymous_identity(self):
        with TemporaryDirectory() as directory:
            git(directory, "init", "-q")
            self.configure(directory)
            git(directory, "config", "user.email", "local" + "@" + "example.test")
            git(directory, "config", "core.hooksPath", str(HOOKS))
            Path(directory, "safe.txt").write_text("safe\n")
            git(directory, "add", "safe.txt")
            result = git(directory, "commit", "-m", "synthetic test", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("noreply", result.stderr)

    def test_pre_push_blocks_outgoing_synthetic_secret(self):
        with TemporaryDirectory() as directory:
            git(ROOT, "clone", "-q", "--no-hardlinks", str(ROOT), directory)
            self.configure(directory)
            Path(directory, "candidate.txt").write_text("token = '" + "B" * 32 + "'\n")
            git(directory, "add", "candidate.txt")
            git(directory, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "synthetic test")
            head = git(directory, "rev-parse", "HEAD").stdout.strip()
            line = f"refs/heads/codex/secure-dev {head} refs/heads/codex/secure-dev {'0'*40}\n"
            result = subprocess.run([sys.executable, str(SCANNER), "push", "origin",
                                     "https://github.com/restartnora18-eng/miaomiao-trading.git"],
                                    cwd=directory, input=line, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("隐私检查阻止", result.stderr)


if __name__ == "__main__":
    unittest.main()
