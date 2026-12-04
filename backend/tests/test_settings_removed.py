"""Settings removed in later versions must not stop wap-web from starting."""

from __future__ import annotations

import logging

import pytest

from wap.settings import load_settings


def test_removed_enable_ax_is_ignored(tmp_path, monkeypatch: pytest.MonkeyPatch, caplog) -> None:  # type: ignore[no-untyped-def]
    toml = tmp_path / "wap.toml"
    toml.write_text('mode = "mock"\nenable_ax = true\n')
    monkeypatch.setenv("WAP_CONFIG", str(toml))
    with caplog.at_level(logging.WARNING, logger="wap"):
        settings = load_settings(data_dir=tmp_path)
    assert not hasattr(settings, "enable_ax")
    assert "enable_ax" in caplog.text and "ignored" in caplog.text


def test_unknown_settings_are_still_rejected(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    toml = tmp_path / "wap.toml"
    toml.write_text('mode = "mock"\nenable_typo = true\n')
    monkeypatch.setenv("WAP_CONFIG", str(toml))
    with pytest.raises(ValueError, match="Unknown settings: enable_typo"):
        load_settings(data_dir=tmp_path)
