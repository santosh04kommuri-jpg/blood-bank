"""Tamper-evident audit chain for the Blood Bank Inventory system.

This module extends the existing `transactions` and `blocks` tables.
It never creates a second audit chain.

How a hash is made (fixed order):
- Take every field of the record except its own hash.
- Put the fields in the order listed in TRANSACTION_FIELDS / BLOCK_FIELDS.
- Turn them into compact JSON (no spaces): separators=(",", ":").
- Hash the UTF-8 text with SHA-256.

All blood-bank data is fake sample data. Student prototype only.
"""

import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ORIGINAL_DB = os.path.join(BASE_DIR, "Blood_Bank_Inventory_Dataset.sqlite")
WORKING_DB = os.path.join(BASE_DIR, "blood_bank_working_copy.sqlite")
DEFAULT_CHECKPOINT = os.path.join(BASE_DIR, "instance", "checkpoint.json")

GENESIS = "GENESIS"

# Fixed field order for hashing. Every field except the record's own hash.
TRANSACTION_FIELDS = (
    "tx_id",
    "sequence_no",
    "block_id",
    "timestamp",
    "action",
    "unit_id",
    "request_id",
    "staff_id",
    "event_metadata_json",
    "previous_hash",
)

BLOCK_FIELDS = (
    "block_id",
    "block_number",
    "timestamp",
    "transaction_ids_json",
    "transaction_hashes_json",
    "previous_block_hash",
)


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------

def sha256_hex(text):
    """Return the SHA-256 hash of a text string as 64 hex characters."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_text(fields, record):
    """Build the fixed-order compact JSON text that gets hashed."""
    ordered = {}
    for name in fields:
        ordered[name] = record[name]
    return json.dumps(ordered, separators=(",", ":"), ensure_ascii=False)


def transaction_hash(record):
    """Work out the hash of one transaction row (dict or sqlite3.Row)."""
    return sha256_hex(canonical_text(TRANSACTION_FIELDS, record))


def block_hash(record):
    """Work out the hash of one block row (dict or sqlite3.Row)."""
    return sha256_hex(canonical_text(BLOCK_FIELDS, record))


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def connect(db_path):
    """Open the SQLite database with foreign keys switched on."""
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def prepare_working_copy(original_path=ORIGINAL_DB, copy_path=WORKING_DB,
                         checkpoint_path=DEFAULT_CHECKPOINT):
    """Copy the original database to a working copy and re-seal its chain.

    The original file is never changed. Re-sealing means the existing 269
    transactions and 27 blocks get new hashes made with our hash method,
    because the original method could not be reproduced.
    """
    if os.path.abspath(original_path) == os.path.abspath(copy_path):
        raise ValueError("Refusing to use the original database as the working copy.")

    shutil.copyfile(original_path, copy_path)
    tx_count, block_count = reseal_chain(copy_path)
    save_checkpoint(copy_path, checkpoint_path)
    return tx_count, block_count


def reseal_chain(db_path):
    """Recompute all transaction and block hashes in order on a copy.

    Only the hash columns (and their previous_hash links, which are
    decided by the new hashes) are written. All other data stays the same.
    Returns (number of transactions, number of blocks).
    """
    con = connect(db_path)
    try:
        transactions = con.execute(
            "SELECT * FROM transactions ORDER BY sequence_no"
        ).fetchall()

        previous_hash = GENESIS
        new_tx_hashes = {}
        for row in transactions:
            tx = dict(row)
            tx["previous_hash"] = previous_hash
            tx_hash = transaction_hash(tx)
            con.execute(
                "UPDATE transactions SET previous_hash = ?, hash = ? WHERE tx_id = ?",
                (previous_hash, tx_hash, tx["tx_id"]),
            )
            new_tx_hashes[tx["tx_id"]] = tx_hash
            previous_hash = tx_hash

        blocks = con.execute(
            "SELECT * FROM blocks ORDER BY block_number"
        ).fetchall()

        previous_block_hash = GENESIS
        for row in blocks:
            block = dict(row)
            block["previous_block_hash"] = previous_block_hash
            tx_ids = json.loads(block["transaction_ids_json"])
            block["transaction_hashes_json"] = json.dumps(
                [new_tx_hashes[tx_id] for tx_id in tx_ids]
            )
            new_block_hash = block_hash(block)
            con.execute(
                "UPDATE blocks SET transaction_hashes_json = ?, "
                "previous_block_hash = ?, block_hash = ? WHERE block_id = ?",
                (block["transaction_hashes_json"], previous_block_hash,
                 new_block_hash, block["block_id"]),
            )
            previous_block_hash = new_block_hash

        con.commit()
        return len(transactions), len(blocks)
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verify_chain(db_path=WORKING_DB):
    """Check every transaction and block hash and every previous_hash link.

    Returns (True, message) when everything is valid, or
    (False, message) naming the first problem found.
    """
    try:
        con = connect(db_path)
    except sqlite3.Error as error:
        return False, "Cannot open the database: %s" % error

    try:
        transaction_rows = con.execute(
            "SELECT * FROM transactions ORDER BY sequence_no"
        ).fetchall()
        block_rows = con.execute(
            "SELECT * FROM blocks ORDER BY block_number"
        ).fetchall()
    except sqlite3.Error as error:
        return False, "Cannot read the audit tables: %s" % error
    finally:
        con.close()

    # 1. Check the transaction chain.
    expected_previous = GENESIS
    stored_tx_hashes = {}
    tx_block_ids = {}
    for position, row in enumerate(transaction_rows, start=1):
        tx = dict(row)
        tx_id = tx["tx_id"]

        if tx["sequence_no"] != position:
            return False, (
                "Transaction %s is out of place: expected sequence_no %d, "
                "found %s." % (tx_id, position, tx["sequence_no"])
            )
        if tx["previous_hash"] != expected_previous:
            return False, (
                "Transaction %s has a broken link to the transaction before it."
                % tx_id
            )
        if tx["hash"] != transaction_hash(tx):
            return False, (
                "Transaction %s was changed (its stored hash no longer matches "
                "its data)." % tx_id
            )

        stored_tx_hashes[tx_id] = tx["hash"]
        tx_block_ids[tx_id] = tx["block_id"]
        expected_previous = tx["hash"]

    # 2. Check the block chain.
    expected_block_previous = GENESIS
    seen_tx_ids = set()
    for position, row in enumerate(block_rows, start=1):
        block = dict(row)
        block_id = block["block_id"]

        if block["block_number"] != position:
            return False, (
                "Block %s is out of place: expected block_number %d, found %s."
                % (block_id, position, block["block_number"])
            )
        if block["previous_block_hash"] != expected_block_previous:
            return False, (
                "Block %s has a broken link to the block before it." % block_id
            )
        if block["block_hash"] != block_hash(block):
            return False, (
                "Block %s was changed (its stored block hash no longer matches "
                "its data)." % block_id
            )

        try:
            listed_ids = json.loads(block["transaction_ids_json"])
            listed_hashes = json.loads(block["transaction_hashes_json"])
        except (TypeError, ValueError):
            return False, "Block %s has unreadable transaction lists." % block_id

        if not isinstance(listed_ids, list) or not isinstance(listed_hashes, list):
            return False, "Block %s has unreadable transaction lists." % block_id
        if len(listed_ids) != len(listed_hashes):
            return False, "Block %s has mismatched transaction lists." % block_id

        for tx_id, listed_hash in zip(listed_ids, listed_hashes):
            if tx_id not in stored_tx_hashes:
                return False, (
                    "Block %s lists transaction %s, which is missing from the "
                    "transactions table." % (block_id, tx_id)
                )
            if tx_id in seen_tx_ids:
                return False, (
                    "Transaction %s is listed more than once in the blocks."
                    % tx_id
                )
            if stored_tx_hashes[tx_id] != listed_hash:
                return False, (
                    "Block %s has the wrong hash for transaction %s."
                    % (block_id, tx_id)
                )
            if tx_block_ids[tx_id] != block_id:
                return False, (
                    "Transaction %s belongs to block %s but is listed in block %s."
                    % (tx_id, tx_block_ids[tx_id], block_id)
                )
            seen_tx_ids.add(tx_id)

        expected_block_previous = block["block_hash"]

    # 3. Every transaction must appear in a block.
    if len(seen_tx_ids) != len(stored_tx_hashes):
        missing = sorted(set(stored_tx_hashes) - seen_tx_ids)
        return False, (
            "These transactions are not stored in any block: %s."
            % ", ".join(missing[:5])
        )

    return True, (
        "Chain is valid: %d transactions in %d blocks."
        % (len(transaction_rows), len(block_rows))
    )


# ---------------------------------------------------------------------------
# Trusted checkpoint
# ---------------------------------------------------------------------------

def save_checkpoint(db_path=WORKING_DB, checkpoint_path=DEFAULT_CHECKPOINT):
    """Save the latest block number and block hash outside the database."""
    con = connect(db_path)
    try:
        last_block = con.execute(
            "SELECT block_number, block_hash FROM blocks "
            "ORDER BY block_number DESC LIMIT 1"
        ).fetchone()
    finally:
        con.close()

    if last_block is None:
        raise ValueError("The database has no blocks to checkpoint.")

    folder = os.path.dirname(checkpoint_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    data = {
        "block_number": last_block["block_number"],
        "block_hash": last_block["block_hash"],
    }
    with open(checkpoint_path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    return data


def load_checkpoint(checkpoint_path=DEFAULT_CHECKPOINT):
    """Read the trusted checkpoint, or return None if there is none."""
    if not os.path.exists(checkpoint_path):
        return None
    with open(checkpoint_path, "r", encoding="utf-8") as file:
        return json.load(file)


def check_checkpoint(db_path=WORKING_DB, checkpoint_path=DEFAULT_CHECKPOINT):
    """Check the chain against the trusted checkpoint.

    Returns (ok, message). Honest new blocks added after the checkpoint
    are allowed: we only require that the checkpoint's block number still
    exists and still has the saved block hash.
    """
    checkpoint = load_checkpoint(checkpoint_path)
    if checkpoint is None:
        return False, "No trusted checkpoint was found."

    con = connect(db_path)
    try:
        block = con.execute(
            "SELECT block_hash FROM blocks WHERE block_number = ?",
            (checkpoint["block_number"],),
        ).fetchone()
        block_count = con.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]
    finally:
        con.close()

    if block is None:
        return False, (
            "Blocks are missing: the checkpoint has block %s but the chain "
            "only has %d blocks." % (checkpoint["block_number"], block_count)
        )
    if block["block_hash"] != checkpoint["block_hash"]:
        return False, (
            "Block %s does not match the trusted checkpoint. The chain may "
            "have been rebuilt." % checkpoint["block_number"]
        )
    return True, "Checkpoint matches block %s." % checkpoint["block_number"]


# ---------------------------------------------------------------------------
# Logging a new event
# ---------------------------------------------------------------------------

def log_event(action, unit_id, request_id=None, staff_id="STF001",
              metadata=None, db_path=WORKING_DB,
              checkpoint_path=DEFAULT_CHECKPOINT):
    """Add one new event as a new transaction and a new block.

    Returns a dict with tx_id, block_id, block_number, hash and block_hash.
    The transaction and block are saved together (both or neither).
    """
    if not isinstance(action, str) or not action.strip():
        raise ValueError("action must be a non-empty text value.")

    # Never add to a chain that is already broken.
    ok, message = verify_chain(db_path)
    if not ok:
        raise ValueError("Refusing to log event: " + message)
    if load_checkpoint(checkpoint_path) is not None:
        ok, message = check_checkpoint(db_path, checkpoint_path)
        if not ok:
            raise ValueError("Refusing to log event: " + message)

    now = datetime.now().isoformat(timespec="seconds")
    metadata_text = json.dumps(
        metadata if metadata is not None else {},
        sort_keys=True,
        separators=(",", ":"),
    )

    con = connect(db_path)
    try:
        last_tx = con.execute(
            "SELECT sequence_no, hash FROM transactions "
            "ORDER BY sequence_no DESC LIMIT 1"
        ).fetchone()
        last_block = con.execute(
            "SELECT block_number, block_hash FROM blocks "
            "ORDER BY block_number DESC LIMIT 1"
        ).fetchone()

        next_sequence = (last_tx["sequence_no"] if last_tx else 0) + 1
        previous_hash = last_tx["hash"] if last_tx else GENESIS
        next_block_number = (last_block["block_number"] if last_block else 0) + 1
        previous_block_hash = last_block["block_hash"] if last_block else GENESIS

        tx_id = "TX%06d" % next_sequence
        block_id = "BLK%04d" % next_block_number

        tx_record = {
            "tx_id": tx_id,
            "sequence_no": next_sequence,
            "block_id": block_id,
            "timestamp": now,
            "action": action,
            "unit_id": unit_id,
            "request_id": request_id,
            "staff_id": staff_id,
            "event_metadata_json": metadata_text,
            "previous_hash": previous_hash,
        }
        tx_hash = transaction_hash(tx_record)

        block_record = {
            "block_id": block_id,
            "block_number": next_block_number,
            "timestamp": now,
            "transaction_ids_json": json.dumps([tx_id]),
            "transaction_hashes_json": json.dumps([tx_hash]),
            "previous_block_hash": previous_block_hash,
        }
        new_block_hash = block_hash(block_record)

        # Insert the block first because transactions.block_id points to it.
        con.execute(
            "INSERT INTO blocks (block_id, block_number, timestamp, "
            "transaction_ids_json, transaction_hashes_json, "
            "previous_block_hash, block_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (block_id, next_block_number, now,
             block_record["transaction_ids_json"],
             block_record["transaction_hashes_json"],
             previous_block_hash, new_block_hash),
        )
        con.execute(
            "INSERT INTO transactions (tx_id, sequence_no, block_id, timestamp, "
            "action, unit_id, request_id, staff_id, event_metadata_json, "
            "previous_hash, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tx_id, next_sequence, block_id, now, action, unit_id, request_id,
             staff_id, metadata_text, previous_hash, tx_hash),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    save_checkpoint(db_path, checkpoint_path)

    return {
        "tx_id": tx_id,
        "block_id": block_id,
        "block_number": next_block_number,
        "hash": tx_hash,
        "block_hash": new_block_hash,
    }
