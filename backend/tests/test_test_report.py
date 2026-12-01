"""tests/make_test_report.py: the generated report never claims hardware verification."""

# ruff: noqa: E501  (Markdown text lines)
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from .conftest import REPO

spec = importlib.util.spec_from_file_location("make_test_report", REPO / "tests" / "make_test_report.py")
assert spec is not None and spec.loader is not None
report = importlib.util.module_from_spec(spec)
sys.modules["make_test_report"] = report  # dataclasses need the module registered
spec.loader.exec_module(report)

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.test_a" name="test_ok" time="0.5"/>
  <testcase classname="tests.test_a" name="test_skip" time="0"><skipped message="needs Linux"/></testcase>
  <testcase classname="tests.test_b" name="test_bad" time="0.1"><failure message="boom">trace</failure></testcase>
</testsuite></testsuites>
"""


def test_report_counts_levels_and_disclaimer(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "junit-hwsim.xml").write_text(JUNIT)
    ok = "".join(line + "\n" for line in JUNIT.splitlines() if "test_bad" not in line)
    (tmp_path / "junit-backend-py3.12.xml").write_text(ok)
    out = tmp_path / "TEST_REPORT.md"
    assert report.main([str(tmp_path), "--output", str(out), "--commit", "abcdef1234567890"]) == 0
    text = out.read_text(encoding="utf-8")
    assert "Not verified on real WiFi hardware" in text
    assert "`abcdef123456`" in text
    assert (
        "| Linux integration: helper + real hostapd on mac80211_hwsim radios | hwsim | 3 | 1 | 1 | 1 |"
        in text
    )
    assert "tests.test_a::test_skip – needs Linux" in text
    assert "tests.test_b::test_bad – boom" in text
    rows = [line for line in text.splitlines() if line.startswith("| Multiple SSIDs")]
    assert rows == [
        "| Multiple SSIDs on one radio (multi-BSS) | ✅ passed | ❌ failed | – | **not verified** |"
    ]
    assert all(
        line.endswith("**not verified** |")
        for line in text.splitlines()
        if line.startswith("| ")
        and "passed" in line
        and "Feature" not in line
        and "Suite" not in line
        and "tests" not in line
    )


def test_no_results_is_an_error(tmp_path: Path) -> None:
    assert report.main([str(tmp_path), "--output", str(tmp_path / "x.md")]) == 1
