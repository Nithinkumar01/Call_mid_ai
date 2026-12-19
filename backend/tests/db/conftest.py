"""Database tests: migrated schema, tenant data removed after every test."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _database(migrated_database: None, clean_tables: None) -> None:
    """Applies the shared fixtures; ``clean_tables`` does the teardown."""
