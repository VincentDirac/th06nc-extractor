"""Coordination helpers for background worker threads in the Tk GUI."""

from __future__ import annotations

import gc
import threading

_lock = threading.Lock()
_depth = 0
_restore_enabled = True


def pause_cyclic_gc() -> None:
    """Pause automatic cyclic GC before starting a worker thread (main thread).

    Tkinter widgets and Variables may only be finalized on the thread that owns
    the Tk interpreter.  They often live in reference cycles, so if a worker
    thread's allocations trigger a GC cycle that collects them, their
    deallocators call into Tcl from the worker thread.  That raises
    ``RuntimeError: main thread is not in main loop`` or deadlocks the worker.
    Disabling automatic GC for the lifetime of the worker and collecting on the
    main thread afterwards avoids this entirely.
    """
    global _depth, _restore_enabled
    with _lock:
        if _depth == 0:
            gc.collect()  # collect pending Tk cycles on the main thread first
            _restore_enabled = gc.isenabled()
            if _restore_enabled:
                gc.disable()
        _depth += 1


def resume_cyclic_gc() -> None:
    """Re-enable automatic GC and collect once no worker is running."""
    global _depth
    with _lock:
        if _depth == 0:
            return
        _depth -= 1
        if _depth == 0 and _restore_enabled:
            gc.enable()
            gc.collect()


def gc_paused() -> bool:
    """Return True while one or more workers hold GC paused (for tests)."""
    with _lock:
        return _depth > 0
