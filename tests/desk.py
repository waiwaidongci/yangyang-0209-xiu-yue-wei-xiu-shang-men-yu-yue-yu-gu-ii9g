"""Fixtures use a fresh SQLite file for every test, including constraints and migrations."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import seed as bootstrap
from runtime import dispatch
from runtime.errors import BusinessError


class Desk(TestCase):
    def setUp(self):
        working = TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.database = Path(working.name) / "service.sqlite3"
        bootstrap(self.database)

    def call(self, name, body=None, role="viewer", key=None):
        return dispatch.invoke(name, body or {}, role, self.database, key)

    def rejects(self, code, name, body=None, role="viewer", status=409):
        with self.assertRaises(BusinessError) as caught:
            self.call(name, body, role)
        self.assertEqual(caught.exception.status, status)
        self.assertEqual(caught.exception.code, code)
