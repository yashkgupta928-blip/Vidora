"""Installer tests. They run install.sh against a throwaway HOME, so they touch nothing real."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(path) as fh:
        return fh.read()


def write(path, text):
    with open(path, "w") as fh:
        fh.write(text)


FILES = ["vidora.py", "vidora_core.py", "vidora_theme.py", "vidora_tray.py", "vidora.png", "README.md", "install.sh"]


@unittest.skipUnless(shutil.which("sh") and sys.platform != "win32", "needs a POSIX shell")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.src = os.path.join(self.tmp.name, "extracted", "vidora")
        os.makedirs(self.home)
        os.makedirs(self.src)
        for name in FILES:
            shutil.copy(os.path.join(ROOT, name), self.src)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "VIDORA_"))}
        self.env["HOME"] = self.home
        # The update test edits an installed file in place. Without this, Python can reuse the
        # bytecode it cached a moment earlier for a same-size file and report the old version.
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.app = os.path.join(self.home, ".local", "share", "vidora")
        self.cmd = os.path.join(self.home, ".local", "bin", "vidora")
        self.entry = os.path.join(self.home, ".local", "share", "applications", "vidora.desktop")
        self.settings = os.path.join(self.home, ".config", "vidora")

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, script, *args):
        return subprocess.run(["sh", script, *args], env=self.env, capture_output=True, text=True, timeout=60)

    def install(self):
        return self.sh(os.path.join(self.src, "install.sh"))

    def version(self):
        out = subprocess.run([self.cmd, "--version"], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def test_install_works_after_the_extracted_folder_is_deleted(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Installed Vidora", r.stdout)
        shutil.rmtree(os.path.dirname(self.src))
        self.assertTrue(self.version().startswith("Vidora "))
        for name in FILES:
            self.assertTrue(os.path.isfile(os.path.join(self.app, name)), name)
        text = read(self.entry)
        self.assertIn(os.path.join(self.app, "vidora.py"), text)
        self.assertIn("Icon=" + os.path.join(self.app, "vidora.png"), text)
        self.assertTrue(os.access(self.cmd, os.X_OK))
        self.assertNotIn(self.src, read(self.cmd))

    def test_running_it_again_reports_a_reinstall_and_an_update_reports_both_versions(self):
        self.install()
        self.assertIn("Reinstalled", self.install().stdout)
        core = os.path.join(self.app, "vidora_core.py")
        text = read(core)
        new_version = self.version()
        write(core, text.replace(new_version.split()[1], "0.0.1", 1))
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Updated: Vidora 0.0.1 -> " + new_version, r.stdout)
        self.assertEqual(self.version(), new_version)

    def test_an_update_keeps_the_settings(self):
        self.install()
        os.makedirs(self.settings)
        write(os.path.join(self.settings, "config.json"), '{"container": "MP4"}')
        self.install()
        self.assertEqual(read(os.path.join(self.settings, "config.json")), '{"container": "MP4"}')

    def test_uninstall_runs_from_the_installed_copy_and_keeps_settings(self):
        self.install()
        os.makedirs(self.settings)
        write(os.path.join(self.settings, "config.json"), "{}")
        shutil.rmtree(os.path.dirname(self.src))
        r = self.sh(os.path.join(self.app, "install.sh"), "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        for path in (self.app, self.cmd, self.entry):
            self.assertFalse(os.path.exists(path), path)
        self.assertTrue(os.path.isfile(os.path.join(self.settings, "config.json")))
        self.assertIn("--purge", r.stdout)

    def test_purge_also_deletes_the_settings(self):
        self.install()
        os.makedirs(self.settings)
        write(os.path.join(self.settings, "config.json"), "{}")
        r = self.sh(os.path.join(self.app, "install.sh"), "--purge")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.settings))
        self.assertFalse(os.path.exists(self.app))

    def test_uninstall_leaves_an_unrelated_vidora_command_alone(self):
        os.makedirs(os.path.dirname(self.cmd))
        write(self.cmd, "#!/bin/sh\necho somebody else's program\n")
        r = self.sh(os.path.join(self.src, "install.sh"), "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.cmd))

    def test_a_folder_with_missing_files_installs_nothing(self):
        os.remove(os.path.join(self.src, "vidora_theme.py"))
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("vidora_theme.py is missing", r.stderr)
        self.assertFalse(os.path.exists(self.app))
        self.assertFalse(os.path.exists(self.cmd))

    def test_an_unknown_option_is_refused(self):
        r = self.sh(os.path.join(self.src, "install.sh"), "--nope")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.app))


if __name__ == "__main__":
    unittest.main()
