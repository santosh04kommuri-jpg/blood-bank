"""Phase 1 tests: hashing, re-sealing, verifying, checkpoint and new events.

All tests run on temporary copies. The original database is never touched.
"""

import hashlib
import os
import shutil
import sqlite3
import tempfile
import unittest

import blockchain


def file_sha256(path):
    """Return the SHA-256 of a whole file, to prove it was not modified."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class BlockchainPhase1Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="bb_test_")
        self.copy_db = os.path.join(self.temp_dir, "test_copy.sqlite")
        self.checkpoint = os.path.join(self.temp_dir, "checkpoint.json")
        self.tx_count, self.block_count = blockchain.prepare_working_copy(
            blockchain.ORIGINAL_DB, self.copy_db, self.checkpoint
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_existing_269_transactions_verify_after_reseal(self):
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)
        self.assertIn("269 transactions in 27 blocks", message)
        self.assertEqual(self.tx_count, 269)
        self.assertEqual(self.block_count, 27)

    def test_every_stored_hash_matches_our_method(self):
        con = sqlite3.connect(self.copy_db)
        con.row_factory = sqlite3.Row
        try:
            transactions = con.execute(
                "SELECT * FROM transactions ORDER BY sequence_no"
            ).fetchall()
            blocks = con.execute(
                "SELECT * FROM blocks ORDER BY block_number"
            ).fetchall()
        finally:
            con.close()

        self.assertEqual(len(transactions), 269)
        self.assertEqual(len(blocks), 27)
        for row in transactions:
            self.assertEqual(row["hash"], blockchain.transaction_hash(row),
                             "bad hash for %s" % row["tx_id"])
        for row in blocks:
            self.assertEqual(row["block_hash"], blockchain.block_hash(row),
                             "bad block hash for %s" % row["block_id"])

    def test_checkpoint_matches_resealed_chain(self):
        ok, message = blockchain.check_checkpoint(self.copy_db, self.checkpoint)
        self.assertTrue(ok, message)

        saved = blockchain.load_checkpoint(self.checkpoint)
        con = sqlite3.connect(self.copy_db)
        try:
            last = con.execute(
                "SELECT block_number, block_hash FROM blocks "
                "ORDER BY block_number DESC LIMIT 1"
            ).fetchone()
        finally:
            con.close()
        self.assertEqual(saved["block_number"], last[0])
        self.assertEqual(saved["block_hash"], last[1])

    def test_new_event_survives_restart(self):
        result = blockchain.log_event(
            "ADD",
            "BU0001",
            metadata={"status": "AVAILABLE"},
            db_path=self.copy_db,
            checkpoint_path=self.checkpoint,
        )
        self.assertEqual(result["tx_id"], "TX000270")
        self.assertEqual(result["block_id"], "BLK0028")
        self.assertEqual(result["block_number"], 28)

        # Read again with a brand new connection (like restarting the app).
        con = sqlite3.connect(self.copy_db)
        con.row_factory = sqlite3.Row
        try:
            tx = con.execute(
                "SELECT * FROM transactions WHERE tx_id = ?", ("TX000270",)
            ).fetchone()
            block = con.execute(
                "SELECT * FROM blocks WHERE block_id = ?", ("BLK0028",)
            ).fetchone()
            old_last = con.execute(
                "SELECT hash FROM transactions WHERE tx_id = ?", ("TX000269",)
            ).fetchone()
            old_block = con.execute(
                "SELECT block_hash FROM blocks WHERE block_id = ?", ("BLK0027",)
            ).fetchone()
        finally:
            con.close()

        self.assertIsNotNone(tx)
        self.assertIsNotNone(block)
        self.assertEqual(tx["action"], "ADD")
        self.assertEqual(tx["unit_id"], "BU0001")
        self.assertEqual(tx["previous_hash"], old_last["hash"])
        self.assertEqual(block["previous_block_hash"], old_block["block_hash"])
        self.assertEqual(block["transaction_ids_json"], '["TX000270"]')

        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)
        self.assertIn("270 transactions in 28 blocks", message)
        ok, message = blockchain.check_checkpoint(self.copy_db, self.checkpoint)
        self.assertTrue(ok, message)

    def test_second_event_links_to_first(self):
        first = blockchain.log_event(
            "REQUEST_CREATED", None, "REQ0001",
            metadata={"quantity": 1},
            db_path=self.copy_db, checkpoint_path=self.checkpoint,
        )
        second = blockchain.log_event(
            "ISSUE", "BU0001", "REQ0001",
            metadata={"status": "ISSUED"},
            db_path=self.copy_db, checkpoint_path=self.checkpoint,
        )
        self.assertEqual(second["tx_id"], "TX000271")
        self.assertEqual(second["block_id"], "BLK0029")
        self.assertEqual(second["block_number"], 29)

        con = sqlite3.connect(self.copy_db)
        try:
            previous = con.execute(
                "SELECT previous_hash FROM transactions WHERE tx_id = ?",
                ("TX000271",),
            ).fetchone()[0]
            prev_block = con.execute(
                "SELECT previous_block_hash FROM blocks WHERE block_id = ?",
                ("BLK0029",),
            ).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(previous, first["hash"])
        self.assertEqual(prev_block, first["block_hash"])

        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)

    def test_original_database_is_never_modified(self):
        before = file_sha256(blockchain.ORIGINAL_DB)
        blockchain.log_event(
            "ADD", "BU0001",
            db_path=self.copy_db, checkpoint_path=self.checkpoint,
        )
        after = file_sha256(blockchain.ORIGINAL_DB)
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
