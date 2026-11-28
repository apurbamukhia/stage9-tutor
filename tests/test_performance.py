"""0.5.1: big tables must not freeze the app (0.3.1-0.5.0 re-measured the whole table per cell)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui.widgets import Table  # noqa: E402


def test_big_table_fills_quickly():
    app = QApplication.instance() or QApplication([])
    t = Table(["Code", "Objective", "Topic", "Status", "Latest", "Retention", "Review"], stretch=1)
    t.resize(1200, 700)
    t.show()
    rows = [[f"9N.{i}", "Objective text that is long enough to wrap onto a second line in the table " * 2,
             f"Topic {i % 8}", ("Not started", "Practising", "Mastery confirmed")[i % 3], f"{i % 100}%",
             "Retention check due", "n/a"] for i in range(400)]
    started = time.perf_counter()
    t.fill(rows, rows)
    app.processEvents()
    took = time.perf_counter() - started
    assert t.rowCount() == 400
    assert took < 5, f"filling 400 rows took {took:.1f}s"
    # wrapped rows are still measured (taller than one line)
    assert t.rowHeight(0) > 40
    # filling again (a refresh) must stay fast too
    started = time.perf_counter()
    t.fill(rows, rows)
    app.processEvents()
    assert time.perf_counter() - started < 5
