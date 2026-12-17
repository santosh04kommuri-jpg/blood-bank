"""Phase 0 smoke test: the blank home page opens."""

import unittest

from app import app


class Phase0Tests(unittest.TestCase):
    def test_home_page_opens(self):
        client = app.test_client()
        response = client.get("/")
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
