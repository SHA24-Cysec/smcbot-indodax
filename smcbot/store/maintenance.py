"""Offline-only maintenance. Never prune accounting/recovery state or auto-restore a live DB."""
import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from smcbot.store.db import SCHEMA_VERSION, open_db, resolve_data_paths

TECHNICAL_TABLES = ("signals", "events", "equity_snapshots")
COUNT_QUERIES = {
    "meta": "SELECT COUNT(*) FROM meta",
    "schema_version": "SELECT COUNT(*) FROM schema_version",
    "positions": "SELECT COUNT(*) FROM positions",
    "orders": "SELECT COUNT(*) FROM orders",
    "fills": "SELECT COUNT(*) FROM fills",
    "signals": "SELECT COUNT(*) FROM signals",
    "events": "SELECT COUNT(*) FROM events",
    "equity_snapshots": "SELECT COUNT(*) FROM equity_snapshots",
    "config_snapshots": "SELECT COUNT(*) FROM config_snapshots",
    "execution_attempts": "SELECT COUNT(*) FROM execution_attempts",
    "realized_events": "SELECT COUNT(*) FROM realized_events",
    "recovery_progress": "SELECT COUNT(*) FROM recovery_progress",
    "exit_requests": "SELECT COUNT(*) FROM exit_requests",
    "position_basis": "SELECT COUNT(*) FROM position_basis",
    "order_context": "SELECT COUNT(*) FROM order_context",
    "execution_trades": "SELECT COUNT(*) FROM execution_trades",
}
RETENTION_QUERIES = {
    "signals": (
        "SELECT COUNT(*) FROM signals WHERE "
        "julianday(created_at_utc) < julianday(?)",
        "DELETE FROM signals WHERE "
        "julianday(created_at_utc) < julianday(?)",
    ),
    "events": (
        "SELECT COUNT(*) FROM events WHERE "
        "julianday(created_at_utc) < julianday(?) AND position_id IS NULL "
        "AND event_type IN ('SCAN','CONFIG')",
        "DELETE FROM events WHERE "
        "julianday(created_at_utc) < julianday(?) AND position_id IS NULL "
        "AND event_type IN ('SCAN','CONFIG')",
    ),
    "equity_snapshots": (
        "SELECT COUNT(*) FROM equity_snapshots WHERE "
        "julianday(created_at_utc) < julianday(?)",
        "DELETE FROM equity_snapshots WHERE "
        "julianday(created_at_utc) < julianday(?)",
    ),
}

def _utc(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp harus timezone-aware")
    return parsed.astimezone(UTC)


def inspect_capacity(conn):
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
    db_path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    return {"allocated_bytes": page_count * page_size,
            "reusable_bytes": freelist * page_size,
            "wal_bytes": Path(str(db_path) + "-wal").stat().st_size
            if Path(str(db_path) + "-wal").exists() else 0,
            "technical_rows": {table: conn.execute(COUNT_QUERIES[table]).fetchone()[0]
                               for table in TECHNICAL_TABLES}}


def _inventory(conn):
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )]
    if any(name not in COUNT_QUERIES for name in tables):
        raise ValueError("nama tabel tidak didukung")
    return {table: conn.execute(COUNT_QUERIES[table]).fetchone()[0]
            for table in sorted(tables)}


def _check(conn):
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("backup integrity_check gagal")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("backup foreign key gagal")
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        raise ValueError("maintenance tidak memigrasikan schema")
    return version


def backup_database(conn, target):
    if conn.in_transaction:
        raise ValueError("selesaikan transaksi sebelum backup")
    target = Path(target)
    if target.exists() or Path(str(target) + ".manifest.json").exists():
        raise FileExistsError("backup/manifest sudah ada")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".backup-", dir=target.parent)
    os.close(fd)
    temp = Path(temporary)
    try:
        dest = sqlite3.connect(temp)
        try:
            conn.backup(dest)
            version = _check(dest)
            counts = _inventory(dest)
            mode = dest.execute("SELECT value FROM meta WHERE key='mode'").fetchone()[0]
        finally:
            dest.close()
        with temp.open("rb") as handle:
            os.fsync(handle.fileno())
        manifest = {"schema_version": version, "mode": mode, "rows": counts,
                    "sha256": hashlib.sha256(temp.read_bytes()).hexdigest(),
                    "created_at_utc": datetime.now(UTC).isoformat()}
        os.link(temp, target)
        manifest_fd = os.open(str(target) + ".manifest.json",
                              os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(manifest_fd, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        _sync_directory(target.parent)
        return manifest
    finally:
        temp.unlink(missing_ok=True)


def verify_backup(path, manifest):
    path = Path(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("backup hash mismatch")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if _check(conn) != manifest["schema_version"] or _inventory(conn) != manifest["rows"]:
            raise ValueError("backup inventory mismatch")
        mode = conn.execute("SELECT value FROM meta WHERE key='mode'").fetchone()[0]
        if mode != manifest["mode"]:
            raise ValueError("backup mode mismatch")
    finally:
        conn.close()
    return True


def prune_technical(conn, cutoff_utc, now_utc, apply=False):
    cutoff, now = _utc(cutoff_utc), _utc(now_utc)
    if cutoff >= now:
        raise ValueError("cutoff harus lebih tua dari now")
    if conn.in_transaction:
        raise ValueError("maintenance butuh connection tanpa transaksi aktif")
    conn.execute("SAVEPOINT technical_retention")
    try:
        counts = {}
        for table in TECHNICAL_TABLES:
            select_sql, delete_sql = RETENTION_QUERIES[table]
            params = (cutoff.isoformat(),)
            counts[table] = conn.execute(select_sql, params).fetchone()[0]
            if apply:
                conn.execute(delete_sql, params)
        conn.execute("RELEASE technical_retention")
        return {"apply": apply, "cutoff_utc": cutoff.isoformat(), "rows": counts}
    except BaseException:
        conn.execute("ROLLBACK TO technical_retention")
        conn.execute("RELEASE technical_retention")
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="Maintenance offline, bot wajib berhenti")
    parser.add_argument("action", choices=("inspect", "backup", "prune"))
    parser.add_argument("--mode", required=True, choices=("paper", "live"))
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--cutoff")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    db = resolve_data_paths(args.mode, args.data_root)["db"]
    if not db.is_file():
        parser.error("DB harus sudah ada; maintenance tidak membuat DB baru")
    probe = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        _check(probe)
    finally:
        probe.close()
    conn = open_db(args.mode, args.data_root)
    try:
        if args.action == "inspect":
            result = inspect_capacity(conn)
        elif args.action == "backup":
            if args.target is None:
                parser.error("backup memerlukan --target baru")
            result = backup_database(conn, args.target)
        else:
            if args.cutoff is None:
                parser.error("prune memerlukan --cutoff timezone-aware")
            if args.apply:
                if args.target is None:
                    parser.error("prune --apply memerlukan --target backup baru")
                manifest = backup_database(conn, args.target)
                verify_backup(args.target, manifest)
            result = prune_technical(conn, args.cutoff, datetime.now(UTC).isoformat(), args.apply)
        print(json.dumps(result, indent=2))
    finally:
        conn.close()


def restore_backup_copy(backup, manifest, target, expected_mode):
    """Restore only to a fresh offline location; never overwrite a runtime DB/WAL."""
    from smcbot.store.ownership import OwnershipLock
    if expected_mode not in ("paper", "live") or manifest["mode"] != expected_mode:
        raise ValueError("restore mode mismatch")
    verify_backup(backup, manifest)
    target = Path(target).resolve()
    owner = OwnershipLock(target.with_suffix(".owner.lock"))
    created = False
    try:
        if any(Path(str(target) + suffix).exists() for suffix in ("", "-wal", "-shm")):
            raise FileExistsError("restore target/sidecar sudah ada")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, "wb") as dest, Path(backup).open("rb") as source:
            import shutil
            shutil.copyfileobj(source, dest)
            dest.flush()
            os.fsync(dest.fileno())
        verify_backup(target, manifest)
        _sync_directory(target.parent)
        return target
    except BaseException:
        if created:
            target.unlink(missing_ok=True)
        raise
    finally:
        owner.close()


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    main()
