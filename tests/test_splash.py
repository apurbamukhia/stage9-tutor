"""v0.9.2: start-up splash, revealing the window when it is ready, and the mode buttons."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _wait(ms):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_splash_draws_in_both_themes(qapp, tmp_path):
    from app.ui.splash import Splash
    for dark in (True, False):
        s = Splash(dark=dark, version="9.9.9")
        s.show()
        s.set_status("Checking your data...")
        img = s.grab()
        assert not img.isNull() and img.width() == Splash.W
        img.save(str(tmp_path / f"splash-{'dark' if dark else 'light'}.png"))
        import shiboken6
        s.finish()
        _wait(400)
        assert not shiboken6.isValid(s), "the splash closes and frees itself after fading out"


class _Win:
    """Stands in for the main window: records what reveal() does to it."""

    def __init__(self, web):
        self.web = web
        self.web_ready = False
        self.opacity = None
        self.shown = False

    def setWindowOpacity(self, v):
        self.opacity = v

    def show(self):
        self.shown = True

    def raise_(self):
        pass

    def activateWindow(self):
        pass


def test_classic_window_is_shown_at_once(qapp):
    from app.main import reveal
    from app.ui.splash import Splash
    win, splash, after = _Win(None), Splash(), []
    splash.show()
    reveal(win, splash, lambda: after.append(1))
    assert win.shown and after == [1] and win.opacity is None


def test_new_screens_stay_hidden_until_ready(qapp):
    from app.main import reveal
    from app.ui.splash import Splash
    win, splash, after = _Win(object()), Splash(), []
    splash.show()
    reveal(win, splash, lambda: after.append(1))
    assert win.shown and win.opacity == 0.0
    _wait(400)
    assert win.opacity == 0.0 and not after, "must stay hidden while the screens load"
    win.web_ready = True
    _wait(600)
    assert win.opacity == 1.0 and after == [1]


def test_new_screens_shown_after_timeout_even_if_not_ready(qapp):
    from app.main import reveal
    from app.ui.splash import Splash
    win, splash = _Win(object()), Splash()
    splash.show()
    reveal(win, splash, timeout=0.3)
    _wait(900)
    assert win.opacity == 1.0


def test_mode_buttons_keep_the_choice(qapp):
    from app.ui.content_ui import RoleChooser
    rc = RoleChooser("standalone")
    assert rc.currentData() == "standalone"
    picked = []
    rc.changed.connect(picked.append)
    rc.buttons[1].click()
    assert rc.currentData() == "studio" and picked == ["studio"]
    rc.setCurrentIndex(rc.findData("student"))
    assert rc.currentData() == "student"
    assert rc.findData("nonsense") == -1
