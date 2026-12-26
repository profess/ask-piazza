from pathlib import Path

import pytest

import ask_piazza.config.piazza as piazza_config_module
from ask_piazza.services.piazza import factory as piazza_factory
from tests.support import run_python_in_clean_process


PIAZZA_ENV_VARS = ("PIAZZA_EMAIL", "PIAZZA_PASSWORD", "PIAZZA_COURSES")


def clear_piazza_config(monkeypatch):
    monkeypatch.setattr(piazza_config_module, "load_project_env", lambda: None)
    for name in PIAZZA_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_package_and_server_import_without_loading_config(tmp_path):
    code = """
import ask_piazza.config.env as config_env

class ForbiddenEnvPath:
    def exists(self):
        raise AssertionError("dotenv was accessed during import")

config_env.PROJECT_ENV_PATH = ForbiddenEnvPath()

import ask_piazza.services.piazza
import ask_piazza.server
"""
    result = run_python_in_clean_process(
        code,
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr


def test_factory_reports_bad_configuration_only_when_requested(monkeypatch):
    clear_piazza_config(monkeypatch)
    monkeypatch.setenv("PIAZZA_EMAIL", "student@example.edu")
    monkeypatch.setattr(piazza_factory, "_piazza_service", None)

    with pytest.raises(RuntimeError, match="Set both PIAZZA_EMAIL"):
        piazza_factory.get_piazza_service()


def test_factory_reuses_one_instance(monkeypatch):
    configured = piazza_config_module.PiazzaConfig(
        email="student@example.edu",
        password="private-password",
        courses={"abc123": "CMSC 132"},
        session_file=Path("unused-session.json"),
    )
    monkeypatch.setattr(piazza_factory, "_piazza_service", None)
    monkeypatch.setattr(piazza_factory, "get_piazza_config", lambda: configured)

    first = piazza_factory.get_piazza_service()
    second = piazza_factory.get_piazza_service()

    assert first is second
