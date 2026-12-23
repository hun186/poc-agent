from pathlib import Path

import pytest

from config import index_loader
from shared.runtime_provenance import index_config_paths


def test_index_config_paths_includes_local_after_env(tmp_path):
    assert index_config_paths(tmp_path, {"APP_ENV": "dev"}) == [
        (tmp_path / "config/indexes.yaml").resolve(strict=False),
        (tmp_path / "config/indexes.dev.yaml").resolve(strict=False),
        (tmp_path / "config/indexes.local.yaml").resolve(strict=False),
    ]


def test_index_config_paths_deduplicates_when_app_env_is_local(tmp_path):
    assert index_config_paths(tmp_path, {"APP_ENV": "local"}) == [
        (tmp_path / "config/indexes.yaml").resolve(strict=False),
        (tmp_path / "config/indexes.local.yaml").resolve(strict=False),
    ]


def test_index_config_paths_includes_local_when_app_env_unset(tmp_path):
    assert index_config_paths(tmp_path, {}) == [
        (tmp_path / "config/indexes.yaml").resolve(strict=False),
        (tmp_path / "config/indexes.local.yaml").resolve(strict=False),
    ]


@pytest.mark.parametrize("selector", ["INDEX_CONFIG", "INDEXES_CONFIG", "INDEXES_CONFIGS"])
def test_index_config_paths_explicit_override_skips_auto_local(tmp_path, selector):
    explicit = tmp_path / "custom.yaml"
    assert index_config_paths(tmp_path, {selector: str(explicit)}) == [
        explicit.resolve(strict=False),
    ]


def test_load_index_mapping_merges_base_dev_and_local(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "indexes.yaml").write_text(
        """topic_index_map:
  news_general:
    indexes: [base_a, base_b]
    description: base desc
default_indexes: [base_default]
""",
        encoding="utf-8",
    )
    (cfg_dir / "indexes.dev.yaml").write_text(
        """topic_index_map:
  news_general:
    indexes: [dev_a, base_a]
    description: dev desc
default_indexes: [dev_default]
""",
        encoding="utf-8",
    )
    (cfg_dir / "indexes.local.yaml").write_text(
        """topic_index_map:
  news_general:
    indexes: [local_a, dev_a]
    description: local desc
default_indexes: [local_default]
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        index_loader,
        "_candidate_config_paths",
        lambda: index_config_paths(tmp_path, {"APP_ENV": "dev"}),
    )

    loaded = index_loader.load_index_mapping()
    assert loaded["topic_index_map"]["news_general"]["indexes"] == [
        "base_a",
        "base_b",
        "dev_a",
        "local_a",
    ]
    assert loaded["topic_index_map"]["news_general"]["description"] == "local desc"
    assert loaded["default"] == ["local_default"]


def test_load_index_mapping_ignores_missing_local_file(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "indexes.yaml").write_text(
        """topic_index_map:
  news_general:
    indexes: [base_a]
default_indexes: [base_default]
""",
        encoding="utf-8",
    )
    (cfg_dir / "indexes.dev.yaml").write_text(
        """topic_index_map:
  news_general:
    indexes: [dev_a]
default_indexes: [dev_default]
""",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        index_loader,
        "_candidate_config_paths",
        lambda: index_config_paths(tmp_path, {"APP_ENV": "dev"}),
    )

    loaded = index_loader.load_index_mapping()
    assert loaded["topic_index_map"]["news_general"]["indexes"] == ["base_a", "dev_a"]
    assert loaded["default"] == ["dev_default"]
