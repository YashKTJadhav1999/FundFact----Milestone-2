"""Helpers to load the YAML config files in `config/`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from config.settings import CONFIG_DIR


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping at the top level")
    return data


@lru_cache
def load_sources(path: Path | None = None) -> dict[str, Any]:
    """Load the source registry (`config/sources.yaml`)."""
    return _load_yaml(path or CONFIG_DIR / "sources.yaml")


@lru_cache
def load_schemes(path: Path | None = None) -> dict[str, Any]:
    """Load the scheme list and aliases (`config/schemes.yaml`)."""
    return _load_yaml(path or CONFIG_DIR / "schemes.yaml")
