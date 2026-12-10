"""Shared test setup.

Tests must not depend on the administrator-maintained config/service_locations.yaml, whose entries change as names
are confirmed or refused by each portal. Every test sees a fixed fixture list instead; tests that pass an explicit
path (and test_shipped_list_is_valid, which reads the shipped file by path) are unaffected.
"""
from __future__ import annotations

import pytest

import demo_locations

FIXTURE = "us: [AWS Europe (Frankfurt)]\neu: []\nau: []\nstage: [AWS US East (N. Virginia)]\n"


@pytest.fixture(autouse=True)
def _fixed_service_locations(tmp_path_factory, monkeypatch):
    f = tmp_path_factory.getbasetemp() / "service_locations.fixture.yaml"
    if not f.exists():
        f.write_text(FIXTURE, encoding="utf-8")
    monkeypatch.setattr(demo_locations, "FILE", f)
