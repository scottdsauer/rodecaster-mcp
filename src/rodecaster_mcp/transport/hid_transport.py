"""The real USB HID transport (hidapi). Never used by tests against hardware.

Rules enforced here (CLAUDE.md):

* **Matching** (rule "never on PID"): VID ``0x19F7`` + usage page ``0xFF00`` +
  product name containing "RODECaster" (Ø folded to O); when Windows reports
  only the generic interface string as the product, manufacturer "RØDE" on
  interface 9 stands in for the name. Ties are broken by
  usage 1, then interface 9; the Pro II is known to expose a second 0xFF00
  interface (PRIOR-ART-NOTES §1).
* **Always drain** (rule 3): :meth:`HidTransport.open` starts a reader thread
  before it returns, i.e. before anyone can write. The thread sits in a
  blocking ``read(256, timeout)`` loop and only pushes raw bytes onto a queue;
  it never parses and never stops until :meth:`close`. If the queue is full,
  the *oldest* report is dropped (counted in :attr:`dropped_reports`), so the
  device is always drained even when nobody consumes.
* **Reader death** (review H-2): any exception in the reader is caught and
  recorded in :attr:`failure`; transient ``OSError``s are retried with a short
  backoff first. On death the reader closes the handle itself, and
  :attr:`is_open` turns false, so ``write()`` is refused. A dead reader never
  coexists with an open, writable handle.
* **One handle** (rule 7). macOS does *not* make the device exclusive (H15):
  the open succeeds even while the RØDECaster App holds it, so this class
  can't detect that. :mod:`~rodecaster_mcp.app_guard` checks for the app's
  process before the manager opens the console. If the open itself fails, we
  raise :class:`DeviceBusyError` naming the RØDE apps.

``hid`` is imported lazily inside :meth:`open`, so importing this module (or
the package) never loads the binding.
"""

from __future__ import annotations

import contextlib
import importlib
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from rodecaster_mcp.protocol.constants import (
    HID_INTERFACE,
    HID_USAGE,
    HID_USAGE_PAGE,
    REPORT_SIZE,
    VENDOR_ID,
)
from rodecaster_mcp.protocol.hid_framing import check_outbound_report
from rodecaster_mcp.transport.base import Transport
from rodecaster_mcp.transport.errors import (
    AmbiguousDeviceError,
    DeviceBusyError,
    DeviceNotFoundError,
    TransportClosedError,
    TransportError,
)

DEFAULT_PRODUCT_MATCH = "rodecaster"
# Folded manufacturer string ("RØDE"), used only when the product string is generic.
MANUFACTURER_MATCH = "rode"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HidDeviceInfo:
    path: bytes
    product: str
    usage_page: int
    usage: int
    interface_number: int


def _fold(text: str) -> str:
    return text.casefold().replace("ø", "o")


def _names_the_console(d: Mapping[str, Any], needle: str) -> bool:
    """True if the entry's strings say this is a RØDECaster control interface.

    Usually the product string names the console. On Windows, hidapi can report
    the interface's own string instead (``'HID Interface'`` on a Duo, fw 1.7.7),
    with the console's name nowhere in the entry. Then accept it only if the
    manufacturer is RØDE and the OS reports interface 9, the main control
    interface.
    """
    if needle in _fold(d.get("product_string") or ""):
        return True
    return (
        _fold(d.get("manufacturer_string") or "") == MANUFACTURER_MATCH
        and d.get("interface_number") == HID_INTERFACE
    )


def select_device(
    infos: Iterable[Mapping[str, Any]],
    *,
    product_match: str = DEFAULT_PRODUCT_MATCH,
    path: bytes | None = None,
) -> HidDeviceInfo:
    """Pick the control interface from ``hid.enumerate()`` output. Never looks at the PID."""
    needle = _fold(product_match)
    found: dict[bytes, HidDeviceInfo] = {}
    for d in infos:
        product = d.get("product_string") or ""
        if (
            d.get("vendor_id") == VENDOR_ID
            and d.get("usage_page") == HID_USAGE_PAGE
            and _names_the_console(d, needle)
        ):
            info = HidDeviceInfo(
                path=bytes(d["path"]),
                product=product,
                usage_page=int(d["usage_page"]),
                usage=int(d.get("usage") or 0),
                interface_number=int(d.get("interface_number", -1)),
            )
            # One entry per path; prefer the usage-1 collection (#54).
            old = found.get(info.path)
            if old is None or (old.usage != HID_USAGE and info.usage == HID_USAGE):
                found[info.path] = info
    candidates = list(found.values())
    if path is not None:
        candidates = [c for c in candidates if c.path == path]
    if not candidates:
        raise DeviceNotFoundError(
            "No RØDECaster HID control interface found (VID 0x19F7, usage page 0xFF00, "
            f"product name containing {product_match!r}, or manufacturer RØDE on "
            f"interface {HID_INTERFACE}). Is the console connected via "
            "its main USB-C port and switched on?"
        )
    # #54: when the OS reports the interface number, only interface 9 is the main
    # control interface. Others (the Pro II's secondary-port interface 3, PID
    # 0x0026, PRIOR-ART-NOTES §1) are never opened, so never sent session-open.
    wrong = [
        c for c in candidates if c.interface_number >= 0 and c.interface_number != HID_INTERFACE
    ]
    candidates = [c for c in candidates if c not in wrong]
    if not candidates:
        raise DeviceNotFoundError(
            "Found a RØDECaster HID interface, but not its main control interface "
            f"(interface {HID_INTERFACE}; found "
            + ", ".join(str(c.interface_number) for c in wrong)
            + "). Connect the console by its main USB-C port, not the secondary one."
        )
    # Tie-breakers, in order: usage 1, then interface 9 (for platforms that
    # don't report the interface number).
    for attr, want in (("usage", HID_USAGE), ("interface_number", HID_INTERFACE)):
        if len(candidates) > 1:
            narrowed = [c for c in candidates if getattr(c, attr) == want]
            candidates = narrowed or candidates
    if len(candidates) > 1:
        raise AmbiguousDeviceError(
            "More than one matching RØDECaster interface: "
            + ", ".join(f"{c.path!r} ({c.product})" for c in candidates)
            + ". Pass path= explicitly."
        )
    return candidates[0]


class HidTransport(Transport):
    def __init__(
        self,
        *,
        path: bytes | None = None,
        product_match: str = DEFAULT_PRODUCT_MATCH,
        read_timeout_ms: int = 50,
        queue_limit: int = 65536,
        retry_backoff_s: float = 0.05,
        max_consecutive_errors: int = 3,
        close_timeout_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        hid_module: Any | None = None,
    ) -> None:
        super().__init__(clock=clock)
        if not 1 <= read_timeout_ms <= 1000:
            raise ValueError("read_timeout_ms must be 1..1000 so close() stays prompt")
        if queue_limit < 1:
            raise ValueError("queue_limit must be positive")
        if not product_match:
            raise ValueError("product_match must be a non-empty string")
        if max_consecutive_errors < 1 or retry_backoff_s < 0:
            raise ValueError("max_consecutive_errors must be >= 1 and retry_backoff_s >= 0")
        self._path = path
        self._product_match = product_match
        self._timeout_ms = read_timeout_ms
        self._backoff = retry_backoff_s
        self._max_errors = max_consecutive_errors
        self._hid = hid_module
        self._close_timeout = close_timeout_s
        self._queue: deque[tuple[bytes, float]] = deque(maxlen=queue_limit)
        self._cond = threading.Condition()
        self._write_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dev: Any = None
        self._failure: BaseException | None = None
        self._reader_done = True
        """Set under ``_write_lock`` as the reader's very last act (review P2-1)."""
        self._orphan: Any = None
        """A handle whose reader did not stop on close; closed when that reader exits."""
        self.device_info: HidDeviceInfo | None = None

    # --- state -----------------------------------------------------------------

    @property
    def failure(self) -> BaseException | None:
        return self._failure or self._send_failure

    @property
    def reader_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_open(self) -> bool:
        # A dead reader must never coexist with a writable handle (rule 3).
        return self._dev is not None and self.failure is None and self.reader_alive

    def _module(self) -> Any:
        if self._hid is None:
            self._hid = importlib.import_module("hid")  # lazy: never at package import
        return self._hid

    # --- lifecycle -----------------------------------------------------------------

    def open(self) -> None:
        if self.is_open:
            return
        if self._orphan is not None:
            raise TransportError(
                "a previous HID handle is still held by a hung reader thread; it will be "
                "closed when that read returns. Try again shortly, or replug the console."
            )
        if self._dev is not None or self._thread is not None:
            self.close()  # recover from a failed/half-open state
            if self._orphan is not None:  # that close could orphan the old handle (#56)
                raise TransportError(
                    "a previous HID handle is still held by a hung reader thread; it "
                    "will be closed when that read returns. Try again shortly, or "
                    "replug the console."
                )
        hid = self._module()
        info = select_device(
            hid.enumerate(VENDOR_ID, 0), product_match=self._product_match, path=self._path
        )
        dev = hid.device()
        try:
            dev.open_path(info.path)
        except OSError as exc:
            raise DeviceBusyError(
                f"Found {info.product} but could not open it ({exc}). It is most likely "
                "held by another process: quit the RØDECaster App / RØDE Central, or "
                "release it from another rodecaster-mcp (e.g. another Claude session), "
                "and try again."
            ) from exc
        self.device_info = info
        self._failure = None
        self._send_failure = None
        self._queue.clear()
        self._stop.clear()
        self._dev = dev
        self._reader_done = False
        thread = threading.Thread(
            target=self._reader, args=(dev,), name="rcd-hid-reader", daemon=True
        )
        try:
            thread.start()  # draining starts before open() returns, so before any write
        except BaseException as exc:
            # No reader means nothing drains reports 2/4 (rule 3): close the handle
            # now rather than leave it open and undrained (#56).
            self._dev, self._reader_done = None, True
            with contextlib.suppress(Exception):
                dev.close()
            raise TransportError(f"could not start the HID reader thread: {exc!r}") from exc
        self._thread = thread
        self.open_epoch += 1

    def close(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.ident is None:
            # Never started: join() would raise before the handle is closed, and
            # no reader will ever set _reader_done (#56).
            self._reader_done = True
        elif thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self._close_timeout)
        with self._write_lock:  # never close the handle under an in-flight write (L-2)
            dev, self._dev = self._dev, None
            if dev is None:
                return
            if not self._reader_done:
                # Decided by a flag the reader sets under this same lock, never by
                # thread.is_alive(): a thread stays "alive" briefly after its last
                # release, which once orphaned the handle forever (review P2-1).
                # Review N-3: never close under a blocked read, but never orphan the
                # handle either. Fail the transport now; the reader closes the
                # handle itself as soon as its read returns.
                self._orphan = dev
                with self._cond:
                    self._failure = TransportError("HID reader hung on close")
                    self._cond.notify_all()
                log.error(
                    "HID reader did not stop within %.1f s; transport marked failed, the "
                    "handle will be closed when the blocked read returns",
                    self._close_timeout,
                )
                return
            with contextlib.suppress(Exception):
                dev.close()

    # --- reader thread ---------------------------------------------------------------

    def _reader(self, dev: Any) -> None:
        errors = 0
        try:
            while not self._stop.is_set():
                try:
                    data = dev.read(REPORT_SIZE, self._timeout_ms)
                except OSError as exc:
                    errors += 1
                    if errors >= self._max_errors:
                        raise
                    log.warning("HID read error %d/%d: %s", errors, self._max_errors, exc)
                    self._stop.wait(self._backoff)
                    continue
                errors = 0
                if data:
                    arrived = self.clock()  # stamped here, not when pumped (N-4)
                    with self._cond:
                        if len(self._queue) == self._queue.maxlen:
                            self.dropped_reports += 1
                        self._queue.append((bytes(data), arrived))
                        self._cond.notify_all()
        except BaseException as exc:  # anything at all: record it, release the device
            log.error("HID reader thread died: %r", exc)
            with self._cond:
                self._failure = exc
                self._cond.notify_all()
            with self._write_lock:
                held, self._dev = self._dev, None
            if held is not None:
                with contextlib.suppress(Exception):
                    held.close()
        finally:
            with self._write_lock:
                self._reader_done = True
                if self._orphan is dev:
                    self._orphan = None
                    with contextlib.suppress(Exception):
                        dev.close()
                    log.warning("hung HID reader exited; orphaned handle closed")

    # --- I/O ---------------------------------------------------------------------------

    def read_stamped(self, timeout: float) -> tuple[bytes, float] | None:
        if self.failure is not None:
            raise TransportError(f"HID reader stopped: {self.failure!r}")
        if not self.is_open:
            raise TransportClosedError("transport is not open")
        with self._cond:
            self._cond.wait_for(lambda: self._queue or self._failure, timeout)
            if self._queue:
                return self._queue.popleft()
            if self._failure is not None:
                raise TransportError(f"HID reader stopped: {self._failure!r}")
            return None

    def _write_report(self, report: bytes) -> None:
        check_outbound_report(report)  # defence in depth (review M-1)
        with self._write_lock:
            dev = self._dev
            if dev is None or self._failure is not None:
                raise TransportClosedError("transport is not open")
            written = dev.write(report)
        if written is None or written < 0:
            raise TransportError(f"hid write failed ({written})")
