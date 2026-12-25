"""On-demand, read-only OBD-II live readings using a configured serial port."""
from dataclasses import dataclass
from math import isfinite
from threading import Lock


class DiagnosticError(Exception):
    """An adapter or vehicle connection could not be used."""


@dataclass(frozen=True)
class Snapshot:
    rpm: float | None
    coolant_c: float | None


_LOCK = Lock()


def read_snapshot(port: str) -> Snapshot:
    """Read two fixed standard PIDs; do not clear faults or change vehicle settings."""
    try:
        import obd
        from serial import SerialException
    except ImportError as exc:
        raise DiagnosticError('بستهٔ اختیاری دیاگ نصب نیست: requirements-obd.txt') from exc
    if not _LOCK.acquire(blocking=False):
        raise DiagnosticError('یک خواندن دیگر در جریان است؛ چند لحظه صبر کن.')
    connection = None
    try:
        connection = obd.OBD(portstr=port, fast=False, timeout=1.0)
        if not connection.is_connected():
            raise DiagnosticError('به خودرو وصل نشد؛ پورت، مبدل و وضعیت سوئیچ را بررسی کن.')

        def read(command, unit: str) -> float | None:
            if not connection.supports(command):
                return None
            response = connection.query(command)
            if response.is_null():
                return None
            value = float(response.value.to(unit).magnitude)
            return value if isfinite(value) else None

        return Snapshot(read(obd.commands.RPM, 'rpm'), read(obd.commands.COOLANT_TEMP, 'degC'))
    except (SerialException, OSError) as exc:
        raise DiagnosticError('پورت مبدل در دسترس نیست؛ اتصال و مجوز دسترسی را بررسی کن.') from exc
    finally:
        try:
            if connection is not None:
                try:
                    connection.close()
                except (SerialException, OSError):
                    pass
        finally:
            _LOCK.release()