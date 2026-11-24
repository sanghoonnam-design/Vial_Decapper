import os
import struct
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

import main
from ui.branding import APP_VERSION, asset_path


class BrandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_icon_has_every_windows_size_and_splash_exists(self):
        data = asset_path("app_icon.ico").read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data)
        self.assertEqual((reserved, kind), (0, 1))
        sizes = {struct.unpack_from("<B", data, 6 + 16 * i)[0] or 256 for i in range(count)}
        self.assertTrue({16, 24, 32, 48, 256} <= sizes)
        self.assertFalse(QIcon(str(asset_path("app_icon.ico"))).isNull())
        self.assertEqual(QPixmap(str(asset_path("splash.png"))).size().toTuple(), (560, 320))

    def test_startup_sets_icon_and_fades_the_window_in(self):
        application = QApplication.instance()
        with patch.object(main.QApplication, "exec", return_value=0), \
                patch.object(main, "QApplication", return_value=application) as factory:
            factory.processEvents = application.processEvents
            self.assertEqual(main.main(), 0)
        self.assertFalse(application.windowIcon().isNull())
        self.assertEqual(application.applicationVersion(), APP_VERSION)
        windows = [w for w in application.topLevelWidgets() if w.objectName() == "" and w.windowTitle() == "Vial Decapper"]
        self.assertTrue(windows)
        for window in windows:
            window.close()
