"""Test setup: import the app from backend/ with a throwaway SQLite database."""
import os
import sys
import tempfile

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{os.path.join(tempfile.mkdtemp(prefix='baumlab-test-'), 'test.db')}")
os.environ.setdefault("SECRET_KEY", "unit-tests-only-not-a-real-secret-0123456789")

# Every model must be registered before create_all(), or foreign keys to tables not yet imported fail
import importlib
import pkgutil

import app.models as _models
for _mod in pkgutil.iter_modules(_models.__path__):
    importlib.import_module(f"app.models.{_mod.name}")
