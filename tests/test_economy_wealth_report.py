import pathlib
import sqlite3
import tempfile
import unittest


class EconomyWealthReportTests(unittest.TestCase):
    def test_catalog_extraction_ignores_nonliteral_handler_values(self):
        from maintenance.economy_wealth_report import extract_catalog_field

        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / "catalog.py"
            source.write_text(
                'CAT = {"A": {"price": 100, "action": handler}, "B": {"price": 200}}',
                encoding="utf-8",
            )
            self.assertEqual({"A": 100, "B": 200}, extract_catalog_field(source, "CAT", "price"))

    def test_database_connection_is_enforced_read_only(self):
        from maintenance.economy_wealth_report import open_readonly_database

        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "players.db"
            writable = sqlite3.connect(path)
            writable.execute("CREATE TABLE sample(value INTEGER)")
            writable.commit()
            writable.close()

            connection = open_readonly_database(path)
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("INSERT INTO sample(value) VALUES (1)")
            connection.close()


if __name__ == "__main__":
    unittest.main()
