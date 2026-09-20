import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from sessionglow.__main__ import DEFAULTS, demo_rows
from sessionglow.model import SessionStore
from sessionglow.panel import Panel


class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = Panel(dict(DEFAULTS), lambda: None, demo=True)
        self.panel.timer.stop()
        self.addCleanup(self.panel.tray.hide)
        self.addCleanup(self.panel.hide)

    def render(self):
        image = QImage(self.panel.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        self.panel.render(image)
        return image

    def test_each_color_rendered_and_all_animations_change_over_time(self):
        self.panel.update_rows(demo_rows(), 1)
        now = time.monotonic()
        for motion in self.panel.motions.values():
            motion.since = now - 1
        first = self.render()
        for index, channel in ((0, "blue"), (1, "red"), (2, "green")):
            sample = first.pixelColor(201, self.panel.HEADER + index * self.panel.ROW + 48)
            channels = {"red": sample.red(), "green": sample.green(), "blue": sample.blue()}
            self.assertEqual(max(channels, key=channels.get), channel)
        QTest.qWait(160)
        for motion in self.panel.motions.values():
            motion.advance(time.monotonic())
        second = self.render()
        for index in range(4):
            area = (38, self.panel.HEADER + index * self.panel.ROW + 35, 344, 26)
            self.assertNotEqual(first.copy(*area), second.copy(*area), f"State {index} should animate")

    def test_new_row_order_reuses_motion_and_moves_continuously(self):
        rows = demo_rows()
        self.panel.update_rows(rows, 1)
        motion = self.panel.motions["demo-0"]
        previous_y = self.panel.positions["demo-0"]
        self.panel.update_rows(rows[1:] + rows[:1], 1)
        self.assertIs(self.panel.motions["demo-0"], motion)
        self.assertEqual(self.panel.positions["demo-0"], previous_y)
        self.panel.set_count(3)
        self.assertEqual(self.panel.height(), self.panel.HEADER + 3 * self.panel.ROW + 48)

    def test_connection_expiry_and_recovery_do_not_change_tube_pixels(self):
        store = SessionStore()
        data = demo_rows()
        # Model the observed case: two projects heartbeat independently, with
        # several differently colored rows sharing the delayed project.
        packet = {"instance_id": "delayed", "sequence": 1, "sessions": data[:4]}
        store.receive(packet, now=0)
        store.receive({"instance_id": "live", "sequence": 1, "sessions": data[4:]}, now=15)
        rows = store.rows(now=15)
        with patch("sessionglow.panel.time.monotonic", return_value=100):
            self.panel.update_rows(rows, store.connection_count(now=15))
            for motion in self.panel.motions.values():
                motion.since = 99
            baseline = self.render()
            before_motion = {key: (m.phase, m.travel, m.state) for key, m in self.panel.motions.items()}

            expired = store.rows(now=21)
            self.assertEqual([row["connected"] for row in expired], [False] * 4 + [True])
            self.assertEqual([row["state"] for row in rows], [row["state"] for row in expired])
            self.panel.update_rows(expired, store.connection_count(now=21))
            disconnected = self.render()

            store.receive(dict(packet, sequence=2), now=22)
            self.panel.update_rows(store.rows(now=22), store.connection_count(now=22))
            reconnected = self.render()
            for index in range(5):
                tube = (38, self.panel.HEADER + index * self.panel.ROW + 35, self.panel.width() - 76, 26)
                with self.subTest(state=data[index]["state"]):
                    self.assertEqual(baseline.copy(*tube), disconnected.copy(*tube))
                    self.assertEqual(baseline.copy(*tube), reconnected.copy(*tube))
            # Connection loss stays visible in the row caption, separately
            # from the animated state. Neighboring rows and motion are intact.
            caption = (202, self.panel.HEADER + 63, 179, 14)
            self.assertNotEqual(baseline.copy(*caption), disconnected.copy(*caption))
            self.assertEqual(baseline.copy(*caption), reconnected.copy(*caption))
            self.assertEqual(before_motion, {key: (m.phase, m.travel, m.state) for key, m in self.panel.motions.items()})


if __name__ == "__main__":
    unittest.main()
