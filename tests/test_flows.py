"""Pytest tests for Prefect flow logic."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


def sha256_of_paths(paths: list[Path]) -> str:
    """Compute stable SHA256 hash of file contents (same as publish.py)."""
    h = hashlib.sha256()
    for p in sorted(paths):
        if p.is_file():
            h.update(p.read_bytes())
            h.update(str(p).encode())
    return h.hexdigest()


class TestHashing:
    """Test content hashing for change detection."""

    def test_hash_is_deterministic(self, tmp_path: Path):
        """Same content produces same hash."""
        f1 = tmp_path / "a.md"
        f2 = tmp_path / "b.md"
        f1.write_text("# Hello")
        f2.write_text("# World")

        hash1 = sha256_of_paths([f1, f2])
        hash2 = sha256_of_paths([f1, f2])
        assert hash1 == hash2

    def test_hash_changes_with_content(self, tmp_path: Path):
        """Different content produces different hash."""
        f1 = tmp_path / "test.md"
        f1.write_text("# Original")
        hash1 = sha256_of_paths([f1])

        f1.write_text("# Modified")
        hash2 = sha256_of_paths([f1])
        assert hash1 != hash2

    def test_hash_order_independent(self, tmp_path: Path):
        """File order doesn't affect hash (sorted internally)."""
        f1 = tmp_path / "a.md"
        f2 = tmp_path / "z.md"
        f1.write_text("aaa")
        f2.write_text("zzz")

        hash1 = sha256_of_paths([f1, f2])
        hash2 = sha256_of_paths([f2, f1])
        assert hash1 == hash2

    def test_empty_list_returns_consistent_hash(self):
        """Empty file list returns a consistent hash."""
        hash1 = sha256_of_paths([])
        hash2 = sha256_of_paths([])
        assert hash1 == hash2
        assert len(hash1) == 64  # SHA256 hex length


class TestRunLog:
    """Test run-log.json handling."""

    def test_run_log_schema(self, tmp_path: Path):
        """Run log should have expected fields."""
        run_log = tmp_path / "run-log.json"
        data = {
            "docs_hash": "abc123",
            "updated_at": "2025-12-06T12:00:00",
            "files_count": 5,
        }
        run_log.write_text(json.dumps(data))

        loaded = json.loads(run_log.read_text())
        assert "docs_hash" in loaded
        assert "updated_at" in loaded
        assert "files_count" in loaded


class TestConfigSchema:
    """Test config.json schema."""

    def test_config_has_required_sections(self):
        """Config file should have marketplace, paths, linkCheck sections."""
        config_path = Path(__file__).parents[1] / "config.json"
        if not config_path.exists():
            pytest.skip("config.json not found")

        config = json.loads(config_path.read_text())
        assert "marketplace" in config
        assert "paths" in config
        assert "linkCheck" in config

    def test_config_marketplace_settings(self):
        """Marketplace config has baseUrl and apiVersion."""
        config_path = Path(__file__).parents[1] / "config.json"
        if not config_path.exists():
            pytest.skip("config.json not found")

        config = json.loads(config_path.read_text())
        assert "baseUrl" in config["marketplace"]
        assert "apiVersion" in config["marketplace"]

    def test_config_paths_settings(self):
        """Paths config has raw, processed, docsPublic."""
        config_path = Path(__file__).parents[1] / "config.json"
        if not config_path.exists():
            pytest.skip("config.json not found")

        config = json.loads(config_path.read_text())
        assert "raw" in config["paths"]
        assert "processed" in config["paths"]
        assert "docsPublic" in config["paths"]


def test_verified_publishers_generator_reads_utf8_with_windows_default(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from flows import render

    output = "═ Verified publishers ✓"
    output_bytes = output.encode("utf-8")

    def run_generator(command, **kwargs):
        assert command[0] == "pwsh"
        kwargs.setdefault("encoding", "cp1252")
        return subprocess.run(
            [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({output_bytes!r})"],
            **kwargs,
        )

    messages = []
    logger = SimpleNamespace(info=messages.append)
    monkeypatch.setattr(render, "subprocess", SimpleNamespace(run=run_generator))
    monkeypatch.setattr(render, "get_run_logger", lambda: logger)

    assert render.generate_verified_publishers_markdown.fn() == 0
    assert output in messages


@pytest.mark.parametrize("github_actions, expected_timeout", [("true", 300), (None, None)])
def test_optional_link_check_time_limit(monkeypatch, github_actions, expected_timeout):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from flows import link_check

    if github_actions:
        monkeypatch.setenv("GITHUB_ACTIONS", github_actions)
    else:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    def run_link_checker(command, *, timeout, **kwargs):
        assert timeout == expected_timeout
        if timeout:
            raise subprocess.TimeoutExpired(command, timeout)
        return subprocess.CompletedProcess(command, 0)

    warnings = []
    logger = SimpleNamespace(info=lambda *args: None, warning=warnings.append)
    runner = SimpleNamespace(run=run_link_checker, TimeoutExpired=subprocess.TimeoutExpired)
    monkeypatch.setattr(link_check.shutil, "which", lambda _: "lychee")
    monkeypatch.setattr(link_check, "subprocess", runner)
    monkeypatch.setattr(link_check, "get_run_logger", lambda: logger)

    assert link_check.check_links.fn() == (1 if github_actions else 0)
    assert bool(warnings) == bool(github_actions)
