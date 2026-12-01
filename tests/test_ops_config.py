"""Конфиги обслуживания: ротация логов и лимиты journald. ./run.sh test"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestOpsConfig(unittest.TestCase):
    def test_logrotate_keeps_eight_weeks_and_copytruncate(self):
        text = (ROOT / "infra" / "logrotate" / "algotrading").read_text(encoding="utf-8")
        for directive in ("weekly", "rotate 8", "compress", "copytruncate",
                          "missingok", "notifempty"):
            self.assertIn(directive, text)
        self.assertIn("results/*.log", text)

    def test_journald_limits(self):
        text = (ROOT / "infra" / "systemd" / "journald-algo.conf").read_text(encoding="utf-8")
        self.assertIn("[Journal]", text)
        self.assertIn("SystemMaxUse=200M", text)
        self.assertIn("MaxRetentionSec=1month", text)

    def test_backup_timer_is_in_deploy_whitelist(self):
        script = (ROOT / "scripts" / "deploy_wsl.sh").read_text(encoding="utf-8")
        for pattern in ("infra/systemd/*.timer", "infra/logrotate/*"):
            self.assertIn(pattern, script)

    def test_restart_reloads_web_and_scheduler(self):
        script = (ROOT / "scripts" / "deploy_wsl.sh").read_text(encoding="utf-8")
        block = script.split('if [ "$RESTART" = 1 ]; then', 1)[1]
        self.assertIn("for unit in algotrading-web.service algotrading-scheduler.service", block)
        self.assertIn("systemctl is-active", block)


class TestDeploySource(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        root = Path(workspace.name)
        self.repo = root / "repo"
        self.script = self.repo / "scripts" / "deploy_wsl.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "scripts" / "deploy_wsl.sh", self.script)

        bin_dir = root / "bin"
        bin_dir.mkdir()
        self.ssh_marker = root / "ssh-called"
        ssh = bin_dir / "ssh"
        ssh.write_text('#!/bin/bash\ntouch "$ALGO_TEST_SSH_MARKER"\nexit 42\n', encoding="utf-8")
        ssh.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "ALGO_TEST_SSH_MARKER": str(self.ssh_marker),
        }

        for path in self.deploy("--list").stdout.splitlines():
            file = self.repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        (self.repo / ".gitignore").write_text("/webui/dist/\n/scripts/ignored.py\n", encoding="utf-8")
        ui_source = self.repo / "webui" / "src" / "App.tsx"
        ui_source.parent.mkdir()
        ui_source.touch()
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "Начальное состояние")

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=Тест", "-c", "user.email=test@example.test",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.repo, check=True, capture_output=True,
        )

    def deploy(self, *args):
        return subprocess.run(
            ["bash", str(self.script), *args],
            cwd=self.repo, env=self.env, capture_output=True, text=True,
        )

    def test_list_does_not_connect_to_wsl(self):
        result = self.deploy("--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("run.sh", result.stdout.splitlines())
        self.assertFalse(self.ssh_marker.exists())

    def test_apply_rejects_modified_and_staged_sources(self):
        (self.repo / "run.sh").write_text("локальная правка", encoding="utf-8")
        for stage in (False, True):
            with self.subTest(stage=stage):
                if stage:
                    self.git("add", "run.sh")
                result = self.deploy("--apply")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("run.sh", result.stdout)
                self.assertFalse(self.ssh_marker.exists())

    def test_apply_rejects_untracked_sources_even_if_ignored(self):
        for name in ("extra.py", "ignored.py"):
            with self.subTest(name=name):
                source = self.repo / "scripts" / name
                source.touch()
                result = self.deploy("--apply")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"scripts/{name}", result.stderr)
                self.assertFalse(self.ssh_marker.exists())
                source.unlink()

    def test_apply_rejects_uncommitted_ui_build_inputs(self):
        for name in ("App.tsx", "Extra.tsx"):
            with self.subTest(name=name):
                (self.repo / "webui" / "src" / name).write_text("локальная правка", encoding="utf-8")
                result = self.deploy("--apply")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(f"webui/src/{name}", result.stdout)
                self.assertFalse(self.ssh_marker.exists())
                if name == "App.tsx":
                    self.git("restore", "webui/src/App.tsx")

    def test_apply_rejects_recursive_copy_of_a_directory(self):
        image = self.repo / "web" / "static" / "img" / "extra"
        image.mkdir(parents=True)
        (image / "draft.png").touch()
        self.git("add", "web/static/img/extra/draft.png")
        self.git("commit", "--quiet", "-m", "Вложенный файл")
        (image / "local.png").touch()
        result = self.deploy("--apply")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("web/static/img/extra", result.stderr)
        self.assertFalse(self.ssh_marker.exists())

    def test_apply_accepts_generated_bundle_and_unrelated_edits(self):
        asset = self.repo / "webui" / "dist" / "assets" / "index-test.js"
        asset.parent.mkdir()
        asset.touch()
        (self.repo / ".gitignore").write_text("/webui/dist/\n", encoding="utf-8")
        result = self.deploy("--apply")
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertTrue(self.ssh_marker.exists())


if __name__ == "__main__":
    unittest.main()
