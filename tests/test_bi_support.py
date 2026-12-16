import sqlite3
import unittest
from datetime import date

from bi_support import build_product_options_query, build_receipt_summary_queries, pagination_bounds


class PaginationBoundsTests(unittest.TestCase):
    def test_clamps_page_and_returns_offset(self):
        self.assertEqual(pagination_bounds(4, 25, 52), (3, 3, 50, 25))

    def test_empty_results_still_have_one_page(self):
        self.assertEqual(pagination_bounds(1, 25, 0), (1, 1, 0, 25))

    def test_invalid_page_size_is_normalized(self):
        self.assertEqual(pagination_bounds(0, 0, 4), (1, 4, 0, 1))


class ReceiptSummaryQueryTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript("""
            CREATE TABLE romaneios (
                id INTEGER PRIMARY KEY,
                numero_romaneio TEXT,
                loja TEXT,
                loja_destino TEXT,
                data_recebimento TEXT,
                fornecedor TEXT,
                conferente TEXT,
                tipo_operacao TEXT
            );
            CREATE TABLE romaneio_itens (
                romaneio_id INTEGER,
                produto TEXT,
                quantidade REAL,
                valor_total REAL
            );
            INSERT INTO romaneios VALUES
                (1, 'R-1', 'LOJA 02', '', '01/12/2026 10:00', 'FORN A', 'ANA', 'Compra'),
                (2, 'R-2', 'LOJA 03', '', '02/12/2026 10:00', 'FORN B', 'BIA', 'Bonificação');
            INSERT INTO romaneio_itens VALUES
                (1, 'MACAXEIRA', 2, 10),
                (1, 'MACAXEIRA', 3, 15),
                (2, 'BANANA', 4, 20);
        """)

    def tearDown(self):
        self.connection.close()

    def test_product_options_include_catalog_and_historical_products(self):
        self.connection.execute("""
            CREATE TABLE produtos (nome TEXT)
        """)
        self.connection.executemany(
            "INSERT INTO produtos (nome) VALUES (?)",
            [("Produto só cadastrado",), (" MACAXEIRA ",)],
        )
        self.connection.execute(
            "INSERT INTO romaneio_itens (romaneio_id, produto, quantidade, valor_total) "
            "VALUES (1, 'Produto histórico', 1, 1)"
        )

        products = self.connection.execute(build_product_options_query()).fetchall()
        self.assertEqual(
            [row[0] for row in products],
            ["BANANA", "MACAXEIRA", "Produto histórico", "Produto só cadastrado"],
        )

    def test_filters_aggregates_and_paginates_in_sqlite(self):
        filters = (
            "TODOS OS TIPOS",
            "TODAS AS LOJAS",
            "MACAXEIRA",
            date(2026, 12, 1),
            date(2026, 12, 1),
            "TODOS OS FORNECEDORES",
            "TODOS OS CONFERENTES",
        )
        count_sql, count_params, page_sql, page_params = build_receipt_summary_queries(
            "sqlite", filters, 25, 0
        )
        total = self.connection.execute(count_sql, count_params).fetchone()[0]
        rows = self.connection.execute(page_sql, page_params).fetchall()
        self.assertEqual(total, 1)
        self.assertEqual(rows[0][0:4], ("LOJA 02", "Compra", "FORN A", "ANA"))
        self.assertEqual(rows[0][4:], (1, 5.0, 25.0))

    def test_postgres_query_uses_bound_parameters(self):
        filters = (
            "Compra",
            "TODAS AS LOJAS",
            "TODOS OS PRODUTOS",
            date(2026, 12, 1),
            date(2026, 12, 31),
            "FORN O'NEIL",
            "TODOS OS CONFERENTES",
        )
        count_sql, count_params, page_sql, page_params = build_receipt_summary_queries(
            "postgres", filters, 50, 100
        )
        self.assertIn("TO_DATE(", count_sql)
        self.assertIn("LIMIT %s OFFSET %s", page_sql)
        self.assertIn("FORN O'NEIL", count_params)
        self.assertEqual(count_params[2:4], (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(page_params[-2:], (50, 100))


if __name__ == "__main__":
    unittest.main()
