"""Tests for automatic row level security on PostgreSQL.

The PostgreSQL tests run only when DATABASE_URL points at PostgreSQL;
on SQLite they check the safe no-op.

    python manage.py test audits
"""

import unittest

from django.db import connection
from django.test import TestCase

from audits.db_security import enable_row_level_security


class SQLiteRLSTests(TestCase):
    @unittest.skipIf(connection.vendor == "postgresql", "SQLite-only behaviour")
    def test_is_a_no_op_on_sqlite(self):
        self.assertEqual(enable_row_level_security(), [])


@unittest.skipUnless(connection.vendor == "postgresql", "requires PostgreSQL")
class PostgresRLSTests(TestCase):
    def table_has_rls(self, table):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT relrowsecurity FROM pg_class WHERE relname = %s "
                "AND relnamespace = current_schema()::regnamespace",
                [table],
            )
            return cursor.fetchone()[0]

    def test_all_django_tables_have_rls_after_migrate(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT relname FROM pg_class WHERE relkind = 'r' "
                "AND relnamespace = current_schema()::regnamespace AND NOT relrowsecurity"
            )
            without_rls = [row[0] for row in cursor.fetchall()]

        self.assertEqual(without_rls, [])
        self.assertTrue(self.table_has_rls("audits_lead"))

    def test_new_tables_are_covered_and_call_is_idempotent(self):
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE rls_probe (id int)")

        self.assertEqual(enable_row_level_security(), ["rls_probe"])
        self.assertTrue(self.table_has_rls("rls_probe"))
        self.assertEqual(enable_row_level_security(), [])

    def test_django_can_still_read_and_write_with_rls_enabled(self):
        from audits.models import Lead

        Lead.objects.create(website="https://example.co.tz", business_name="RLS probe")

        self.assertEqual(Lead.objects.filter(business_name="RLS probe").count(), 1)
