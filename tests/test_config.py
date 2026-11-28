import os

from tracker.config import load_config

from conftest import REPO


def test_loads_repo_config():
    config = load_config(REPO / "config.toml")
    assert config.model.startswith("gemini-")
    assert config.ai["provider"] == "fake"
    assert 0 <= config.temperature <= 2
    assert config.batch_size > 0
    assert config.path("prompts") == REPO / "prompts"


def test_tracker_config_env_and_relative_paths(project):
    config = load_config()
    assert config.root == project
    assert config.path("raw") == project / "data" / "raw"
    assert config.batch_size == 2


def test_repo_config_request_cap_is_below_free_tier():
    config = load_config(REPO / "config.toml")
    assert 0 < config.max_requests < 500  # Gemini 3.5 Flash-Lite free tier: 500 RPD
    assert config.min_request_gap >= 60 / 15  # 15 RPM
    assert config.batch_size == 50


def test_tracker_provider_env_overrides(project, monkeypatch):
    monkeypatch.setenv("TRACKER_PROVIDER", "gemini")
    assert load_config().provider == "gemini"


def test_retry_defaults(project):
    assert load_config().retry["max_retries"] == 5


def test_dotenv_loaded_without_overriding_real_env(project, monkeypatch):
    (project / ".env").write_text("# comment\nTEMPLATE_TEST_A=from_file\nTEMPLATE_TEST_B='quoted'\n")
    monkeypatch.setenv("TEMPLATE_TEST_A", "from_env")
    monkeypatch.delenv("TEMPLATE_TEST_B", raising=False)
    load_config()
    assert os.environ["TEMPLATE_TEST_A"] == "from_env"
    assert os.environ["TEMPLATE_TEST_B"] == "quoted"
    monkeypatch.delenv("TEMPLATE_TEST_B")
