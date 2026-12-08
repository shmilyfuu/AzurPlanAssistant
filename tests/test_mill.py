import unittest

from azurplan.mill import batch_quantity, parse_stock


class MillTests(unittest.TestCase):
    def test_batch_quantity(self):
        for stock, reserve, capacity, expected in (
            (100, 20, 30, 30), (40, 20, 30, 20), (10, 20, 30, 0),
            (100, 0, 30, 30), (0, 0, 30, 0), (20, 20, 30, 0),
        ):
            with self.subTest(stock=stock, reserve=reserve, capacity=capacity):
                self.assertEqual(batch_quantity(stock, reserve, capacity), expected)

    def test_invalid_batch(self):
        for args in ((1, 0, 0), (-1, 0, 10), (10, -1, 10), (10, 0, -1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                batch_quantity(*args)

    def test_numeric_stock(self):
        self.assertEqual(parse_stock("123", 0.99), 123)
        self.assertEqual(parse_stock("1,234", 0.99), 1234)
        self.assertEqual(parse_stock("0", 0.99), 0)

    def test_reject_ambiguous_stock(self):
        for text in ("12/99", "1.2万", "12 34", "1O0", "库存100", "12,34", ""):
            self.assertIsNone(parse_stock(text, 0.99))
        self.assertIsNone(parse_stock("100", 0.89))
        self.assertIsNone(parse_stock("100", float("nan")))


if __name__ == "__main__":
    unittest.main()
