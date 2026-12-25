"""Verify and recover trusted, exported Car Log SQLite snapshots offline."""
import argparse
from contextlib import closing
from pathlib import Path
import os
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory

from car_log import KINDS, calendar_date, number


class BackupError(ValueError):
    """The input cannot be used as a Car Log backup."""


REQUIRED = dict(id='INTEGER', day='TEXT', kind='TEXT', title='TEXT', cost='INTEGER',
                odo='INTEGER', amount='TEXT', due_day='TEXT', due_odo='INTEGER')
OPTIONAL = dict(reference='INTEGER', trashed_at='TEXT')


def validate_snapshot(snapshot):
    with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        if db.execute('PRAGMA integrity_check(1)').fetchone() != ('ok',):
            raise BackupError('بررسی سلامت SQLite ناموفق بود.')
        objects = db.execute("""SELECT type, name, sql FROM sqlite_master
                                WHERE type IN ('table', 'trigger', 'view') AND name NOT GLOB 'sqlite_*'""").fetchall()
        if (len(objects) != 1 or objects[0][:2] != ('table', 'entries')
                or not (objects[0][2] or '').upper().startswith('CREATE TABLE ')):
            raise BackupError('این فایل ساختار پشتیبان دفتر خودرو را ندارد.')
        info = db.execute('PRAGMA table_xinfo(entries)').fetchall()
        columns = {row[1]: row[2].upper() for row in info}
        if (columns != {**REQUIRED, **{name: kind for name, kind in OPTIONAL.items() if name in columns}}
                or any(row[6] or row[5] != (1 if row[1] == 'id' else 0) for row in info)):
            raise BackupError('ستون‌های سوابق با این نسخهٔ دفتر خودرو سازگار نیستند.')
        reference = 'reference' if 'reference' in columns else '0'
        trash = 'trashed_at' if 'trashed_at' in columns else 'NULL'
        active = trashed = 0
        rows = db.execute(f'SELECT id, day, kind, title, cost, odo, amount, due_day, due_odo, {reference}, {trash} FROM entries')
        for entry_id, day, kind, title, cost, odo, amount, due_day, due_odo, marker, trashed_at in rows:
            try:
                if (entry_id < 1 or not isinstance(day, str) or calendar_date(day) != day
                        or kind not in KINDS or not isinstance(title, str)
                        or any(type(value) is not int or value < 0 for value in (cost, odo))
                        or (due_odo is not None and (type(due_odo) is not int or due_odo < 0))
                        or (due_day is not None and (not isinstance(due_day, str) or calendar_date(due_day) != due_day))
                        or (amount is not None and (not isinstance(amount, str) or number(amount, 'مقدار', True) <= 0))
                        or type(marker) is not int or marker not in (0, 1)
                        or (trashed_at is not None and not isinstance(trashed_at, str))):
                    raise ValueError
            except ValueError:
                raise BackupError(f'سابقهٔ شمارهٔ {entry_id} دادهٔ ناسازگار دارد.') from None
            if trashed_at is None:
                active += 1
            else:
                trashed += 1
        return active, trashed


def has_sidecar(path):
    return any(os.path.lexists(str(path) + suffix) for suffix in ('-journal', '-wal', '-shm'))


def write_new_database(snapshot, destination):
    if os.path.lexists(destination) or has_sidecar(destination):
        raise BackupError('مقصد یا فایل جانبی آن از قبل وجود دارد؛ نام جدیدی انتخاب کن.')
    try:
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600)
    except FileExistsError:
        raise BackupError('مقصد از قبل وجود دارد؛ نام جدیدی انتخاب کن.') from None
    try:
        with os.fdopen(fd, 'wb') as target, snapshot.open('rb') as source:
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def process_backup(source, destination=None):
    source = source.expanduser().resolve(strict=True)
    if not source.is_file() or has_sidecar(source):
        raise BackupError('فقط فایل پشتیبان دانلودشده از دفتر خودرو را انتخاب کن؛ نه پایگاه دادهٔ در حال استفاده.')
    # Validate the same bytes that will be restored, with no modifications to the original.
    with TemporaryDirectory(prefix='car-log-') as directory:
        snapshot = Path(directory) / 'snapshot.sqlite3'
        with source.open('rb') as original:
            if original.read(16) != b'SQLite format 3\x00':
                raise BackupError('فایل SQLite معتبر نیست؛ فایل CSV را نمی‌توان بازیابی کرد.')
            original.seek(0)
            with snapshot.open('xb') as copy:
                shutil.copyfileobj(original, copy)
        try:
            counts = validate_snapshot(snapshot)
        except sqlite3.Error:
            raise BackupError('فایل SQLite خراب است یا خواندن ساختار آن ممکن نیست.') from None
        if destination is not None:
            write_new_database(snapshot, destination.expanduser())
        return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description='بررسی و بازیابی محلی پشتیبان دفتر خودرو')
    sub = parser.add_subparsers(dest='command', required=True)
    verify = sub.add_parser('verify', help='بررسی سلامت پشتیبان')
    verify.add_argument('backup', type=Path)
    restore = sub.add_parser('restore', help='بازیابی در یک فایل جدید')
    restore.add_argument('backup', type=Path)
    restore.add_argument('destination', type=Path)
    args = parser.parse_args(argv)
    try:
        active, trashed = process_backup(args.backup, getattr(args, 'destination', None))
    except (BackupError, OSError, RuntimeError) as exc:
        print(f'خطا: {exc}', file=sys.stderr)
        return 1
    print(f'بررسی پشتیبان موفق بود: {active} سابقهٔ فعال، {trashed} سابقه در سطل بازیافت.')
    if args.command == 'restore':
        print(f'فایل بازیابی‌شده: {args.destination.expanduser().absolute()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())