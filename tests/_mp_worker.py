"""Helper for the multiprocessing migration test (must be importable by spawn)."""


def open_tracker(path: str, barrier, out) -> None:
    from jobpilot.tracker import db
    from jobpilot.tracker.repo import Tracker

    barrier.wait(timeout=30)  # all processes open the old DB at the same moment
    try:
        t = Tracker.open(path)
        out.put(db.schema_version(t.conn))
        t.close()
    except Exception as e:  # report instead of dying silently
        out.put(f"{type(e).__name__}: {e}")
