"""Phase 1 tests: hashing, re-sealing, verifying, checkpoint and new events.

All tests run on temporary copies. The original database is never touched.
"""

import hashlib
import json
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


class TamperPhase2Tests(unittest.TestCase):
    """Try to cheat on a temporary copy and check that we get caught."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="bb_tamper_")
        self.copy_db = os.path.join(self.temp_dir, "test_copy.sqlite")
        self.checkpoint = os.path.join(self.temp_dir, "checkpoint.json")
        blockchain.prepare_working_copy(
            blockchain.ORIGINAL_DB, self.copy_db, self.checkpoint
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def run_sql(self, sql, params=()):
        """Pretend to be someone editing the database file by hand."""
        con = sqlite3.connect(self.copy_db)
        try:
            con.execute(sql, params)
            con.commit()
        finally:
            con.close()

    def count(self, table):
        con = sqlite3.connect(self.copy_db)
        try:
            return con.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
        finally:
            con.close()

    # 1. Edited block is detected -----------------------------------------

    def test_edited_transaction_is_detected(self):
        self.run_sql(
            "UPDATE transactions SET action = 'ISSUE' WHERE tx_id = 'TX000005'"
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("TX000005", message)
        self.assertIn("changed", message)

    def test_edited_block_is_detected(self):
        self.run_sql(
            "UPDATE blocks SET timestamp = '2026-12-31T00:00:00' "
            "WHERE block_id = 'BLK0005'"
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("BLK0005", message)
        self.assertIn("changed", message)

    def test_edited_metadata_is_detected(self):
        self.run_sql(
            "UPDATE transactions SET event_metadata_json = '{}' "
            "WHERE tx_id = 'TX000002'"
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("TX000002", message)

    # 2. Broken link is detected -----------------------------------------

    def test_broken_transaction_link_is_detected(self):
        self.run_sql(
            "UPDATE transactions SET previous_hash = ? WHERE tx_id = 'TX000100'",
            ("0" * 64,),
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("TX000100", message)
        self.assertIn("broken link", message)

    def test_broken_block_link_is_detected(self):
        self.run_sql(
            "UPDATE blocks SET previous_block_hash = ? WHERE block_id = 'BLK0010'",
            ("0" * 64,),
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("BLK0010", message)
        self.assertIn("broken link", message)

    # 3. Deleted or reordered block is detected ---------------------------

    def test_deleted_middle_block_is_detected(self):
        self.run_sql("DELETE FROM blocks WHERE block_id = 'BLK0010'")
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("out of place", message)

    def test_deleted_middle_transactions_are_detected(self):
        self.run_sql(
            "DELETE FROM transactions WHERE block_id = 'BLK0010'"
        )
        self.run_sql("DELETE FROM blocks WHERE block_id = 'BLK0010'")
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        # TX000101 is now in position 91, so it is the first one out of place.
        self.assertIn("TX000101", message)
        self.assertIn("out of place", message)

    def test_reordered_blocks_are_detected(self):
        # Swap block numbers 5 and 6 using a temporary number.
        self.run_sql(
            "UPDATE blocks SET block_number = 999 WHERE block_id = 'BLK0005'"
        )
        self.run_sql(
            "UPDATE blocks SET block_number = 5 WHERE block_id = 'BLK0006'"
        )
        self.run_sql(
            "UPDATE blocks SET block_number = 6 WHERE block_id = 'BLK0005'"
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        # The swapped-in block no longer links to the block before it.
        self.assertIn("BLK0006", message)
        self.assertIn("broken link", message)

    def test_reordered_transactions_in_a_block_are_detected(self):
        con = sqlite3.connect(self.copy_db)
        try:
            ids_text, hashes_text = con.execute(
                "SELECT transaction_ids_json, transaction_hashes_json "
                "FROM blocks WHERE block_id = 'BLK0001'"
            ).fetchone()
        finally:
            con.close()
        reversed_ids = json.dumps(list(reversed(json.loads(ids_text))))
        reversed_hashes = json.dumps(list(reversed(json.loads(hashes_text))))
        self.run_sql(
            "UPDATE blocks SET transaction_ids_json = ?, "
            "transaction_hashes_json = ? WHERE block_id = 'BLK0001'",
            (reversed_ids, reversed_hashes),
        )
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertFalse(ok)
        self.assertIn("BLK0001", message)

    def test_deleted_newest_block_is_caught_by_checkpoint(self):
        # Delete the newest block and its transactions completely.
        self.run_sql("DELETE FROM transactions WHERE block_id = 'BLK0027'")
        self.run_sql("DELETE FROM blocks WHERE block_id = 'BLK0027'")

        # The remaining chain is internally consistent ...
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)
        self.assertIn("260 transactions in 26 blocks", message)

        # ... but the checkpoint remembers block 27, so the deletion is caught.
        ok, message = blockchain.check_checkpoint(self.copy_db, self.checkpoint)
        self.assertFalse(ok)
        self.assertIn("Blocks are missing", message)

    # 4. Fully rebuilt chain is detected using the checkpoint -------------

    def test_fully_rebuilt_chain_is_caught_by_checkpoint(self):
        # Attacker edits an old transaction ...
        self.run_sql(
            "UPDATE transactions SET action = 'ISSUE' WHERE tx_id = 'TX000001'"
        )
        # ... and rebuilds every hash in the whole chain so links look valid.
        blockchain.reseal_chain(self.copy_db)

        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)  # Looks valid without the checkpoint.

        ok, message = blockchain.check_checkpoint(self.copy_db, self.checkpoint)
        self.assertFalse(ok)
        self.assertIn("does not match the trusted checkpoint", message)

    # 5. Honest new blocks after the checkpoint still pass -----------------

    def test_honest_new_blocks_after_checkpoint_still_pass(self):
        # Add two honest events without touching the saved checkpoint file.
        other_checkpoint = os.path.join(self.temp_dir, "other_checkpoint.json")
        first = blockchain.log_event(
            "ADD", "BU0001", metadata={"status": "AVAILABLE"},
            db_path=self.copy_db, checkpoint_path=other_checkpoint,
        )
        second = blockchain.log_event(
            "MOVE", "BU0001", metadata={"old_slot": "R1-S1-P01",
                                        "new_slot": "R1-S1-P02"},
            db_path=self.copy_db, checkpoint_path=other_checkpoint,
        )
        self.assertEqual(first["block_number"], 28)
        self.assertEqual(second["block_number"], 29)

        # The old checkpoint (block 27) still passes with the extra blocks.
        ok, message = blockchain.verify_chain(self.copy_db)
        self.assertTrue(ok, message)
        self.assertIn("271 transactions in 29 blocks", message)
        ok, message = blockchain.check_checkpoint(self.copy_db, self.checkpoint)
        self.assertTrue(ok, message)
        self.assertIn("block 27", message)

    # Extra safety: log_event refuses to add to a bad chain ----------------

    def test_log_event_refuses_tampered_chain(self):
        self.run_sql(
            "UPDATE transactions SET action = 'ISSUE' WHERE tx_id = 'TX000010'"
        )
        with self.assertRaises(ValueError) as caught:
            blockchain.log_event(
                "ADD", "BU0001",
                db_path=self.copy_db, checkpoint_path=self.checkpoint,
            )
        self.assertIn("Refusing to log event", str(caught.exception))
        self.assertEqual(self.count("transactions"), 269)
        self.assertEqual(self.count("blocks"), 27)

    def test_log_event_refuses_rebuilt_chain(self):
        self.run_sql(
            "UPDATE transactions SET action = 'ISSUE' WHERE tx_id = 'TX000010'"
        )
        blockchain.reseal_chain(self.copy_db)
        with self.assertRaises(ValueError) as caught:
            blockchain.log_event(
                "ADD", "BU0001",
                db_path=self.copy_db, checkpoint_path=self.checkpoint,
            )
        self.assertIn("checkpoint", str(caught.exception).lower())
        self.assertEqual(self.count("blocks"), 27)


if __name__ == "__main__":
    unittest.main()
