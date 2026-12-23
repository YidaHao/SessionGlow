import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, Qt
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

    def test_limit_replacement_slides_and_fades_without_losing_review_effect(self):
        store = self.install_review_store()
        extra = dict(demo_rows()[2], id="older", title="Older unreviewed task", last_started=0)
        store.receive({"instance_id": "test", "sequence": 2, "sessions": [extra]})
        start = time.monotonic() + 1
        with patch("sessionglow.panel.time.monotonic", return_value=start):
            motion = self.panel.motions["demo-2"]
            self.assertTrue(self.panel.mark_reviewed("demo-2", 3, True))
            self.assertEqual([r["id"] for r in self.panel.rows], ["demo-0", "demo-1", "demo-3", "demo-4", "older"])
            self.assertEqual(self.panel.departing["demo-2"]["state"], "reviewed")
            self.assertIs(self.panel.motions["demo-2"], motion)
            self.assertEqual(self.panel.positions["demo-2"], self.panel.HEADER + 2 * self.panel.ROW)
            self.assertEqual(self.panel.positions["older"], self.panel.HEADER + 5 * self.panel.ROW)
            self.assertEqual(self.panel.row_opacities["older"], 0)
            self.render()
        with patch("sessionglow.panel.time.monotonic", return_value=start + 0.4):
            self.render()
            self.assertGreater(self.panel.positions["demo-2"], self.panel.HEADER + 2 * self.panel.ROW)
            self.assertLess(self.panel.positions["demo-2"], self.panel.HEADER + 5 * self.panel.ROW)
            self.assertAlmostEqual(self.panel.row_opacities["demo-2"], 0.5)
            self.assertAlmostEqual(self.panel.row_opacities["older"], 0.5)
            self.assertIn("demo-2", self.panel.review_effects)
            original_transition = self.panel.row_transitions["demo-2"]
            self.panel.update_rows([dict(r, connected=False) for r in self.panel.rows], 0)
            self.assertEqual(self.panel.row_transitions["demo-2"], original_transition)
        with patch("sessionglow.panel.time.monotonic", return_value=start + 0.9):
            self.render()
            self.assertNotIn("demo-2", self.panel.motions)
            self.assertNotIn("demo-2", self.panel.review_effects)
            self.assertEqual(self.panel.positions["older"], self.panel.HEADER + 4 * self.panel.ROW)
            self.assertEqual(self.panel.row_opacities["older"], 1)
            self.assertEqual(self.panel.row_transitions, {})

    def test_layout_reversal_reuses_position_opacity_motion_and_stacking(self):
        rows = demo_rows()
        self.panel.update_rows(rows, 1)
        initial = time.monotonic()
        extra = dict(rows[0], id="entering")
        self.panel.update_rows(rows[1:] + [extra], 1)
        with patch("sessionglow.panel.time.monotonic", return_value=initial + 0.3):
            self.render()
            before_positions = dict(self.panel.positions)
            before_opacities = dict(self.panel.row_opacities)
            motion = self.panel.motions["demo-0"]
            order = list(self.panel.paint_order)
            self.panel.update_rows(rows, 1)
            self.assertEqual(self.panel.positions, before_positions)
            self.assertEqual(self.panel.row_opacities, before_opacities)
            self.assertEqual(self.panel.paint_order, order)
            self.assertIs(self.panel.motions["demo-0"], motion)
            self.assertNotIn("demo-0", self.panel.departing)
            self.assertIn("entering", self.panel.departing)
        with patch("sessionglow.panel.time.monotonic", return_value=initial + 1.2):
            self.render()
            self.assertNotIn("entering", self.panel.motions)
            self.assertEqual(self.panel.positions["demo-0"], self.panel.HEADER)
            self.assertEqual(self.panel.row_opacities["demo-0"], 1)

    def test_departing_rows_do_not_draw_over_header_or_footer(self):
        self.panel.update_rows(demo_rows(), 1)
        start = time.monotonic()
        self.panel.update_rows([], 1)
        with patch("sessionglow.panel.time.monotonic", return_value=start + 0.3):
            partial = self.render()
        with patch("sessionglow.panel.time.monotonic", return_value=start + 1.2):
            empty = self.render()
        self.assertEqual(partial.copy(0, 0, self.panel.width(), self.panel.HEADER - 4),
                         empty.copy(0, 0, self.panel.width(), self.panel.HEADER - 4))
        self.assertEqual(partial.copy(0, self.panel.height() - 45, self.panel.width(), 45),
                         empty.copy(0, self.panel.height() - 45, self.panel.width(), 45))
        self.assertEqual(self.panel.motions, {})
        self.assertEqual(self.panel.departing, {})

    def test_departing_rows_are_not_clickable_and_shield_rows_below(self):
        rows = demo_rows()
        self.panel.update_rows(rows, 1)
        last = rows[-1]
        self.panel.update_rows(rows[:-1], 1)
        self.panel.positions[rows[0]["id"]] = self.panel.positions[last["id"]]
        point = QPoint(170, round(self.panel.positions[last["id"]] + 48))
        self.assertIsNone(self.panel.row_at(point, tube_only=True))
        self.assertIsNone(self.panel.row_at(QPoint(170, self.panel.height() - 20)))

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

    def install_review_store(self):
        store = SessionStore()
        store.receive({"instance_id": "test", "sequence": 1, "sessions": demo_rows()})
        def review(sid, stamp, value):
            if store.set_reviewed(sid, stamp, value):
                return store.rows(self.panel.settings["max_sessions"])
            return None
        self.panel.review_session = review
        self.panel.update_rows(store.rows(), 1)
        return store

    def test_click_review_and_context_unread_reorder_without_resetting_motion(self):
        store = self.install_review_store()
        point = QPoint(170, self.panel.HEADER + 2 * self.panel.ROW + 48)
        ordering = [r["id"] for r in self.panel.rows]
        motion = self.panel.motions["demo-2"]
        with patch("sessionglow.panel.time.monotonic", return_value=motion.since + 1):
            before = motion.values(time.monotonic())
            QTest.mouseClick(self.panel, Qt.LeftButton, pos=point)
            self.assertEqual(store.rows()[-1]["state"], "reviewed")
            self.assertEqual(self.panel.rows[-1]["state"], "reviewed")
            self.assertEqual(motion.values(time.monotonic()), before)
            self.assertEqual(self.panel.positions["demo-2"], self.panel.HEADER + 2 * self.panel.ROW)
        self.assertIn("demo-2", self.panel.review_effects)
        # A second click is harmless; unread is an explicit context action.
        QTest.mouseClick(self.panel, Qt.LeftButton, pos=point)
        self.assertEqual(self.panel.rows[-1]["state"], "reviewed")
        QTest.mouseClick(self.panel, Qt.RightButton, pos=point)
        menu = self.panel.row_menu
        self.addCleanup(menu.close)
        self.assertIn("标记为未审阅", menu.actions()[0].text())
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual(store.rows()[2]["state"], "done")
        self.assertEqual(self.panel.rows[2]["state"], "done")
        self.assertEqual(ordering, [r["id"] for r in self.panel.rows])
        self.assertIs(motion, self.panel.motions["demo-2"])

    def test_failed_click_dissolves_and_context_undo_restores_failure(self):
        store = self.install_review_store()
        point = QPoint(170, self.panel.HEADER + self.panel.ROW + 48)
        motion = self.panel.motions["demo-1"]
        QTest.mouseClick(self.panel, Qt.LeftButton, pos=point)
        self.assertEqual(store.rows()[-1]["state"], "reviewed")
        self.assertEqual(store.rows()[-1]["agent_state"], "failed")
        self.assertIn("demo-1", self.panel.review_effects)
        self.assertEqual(motion.state, "reviewed")
        self.panel.open_row_menu(self.panel.rows[-1], self.panel.mapToGlobal(point))
        menu = self.panel.row_menu
        self.addCleanup(menu.close)
        self.assertIn("恢复任务失败", menu.actions()[0].text())
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual(store.rows()[1]["state"], "failed")
        self.assertEqual(self.panel.rows[1]["state"], "failed")
        self.assertEqual(motion.state, "failed")

    def test_hit_testing_uses_animated_positions_and_ignores_noncompleted_rows(self):
        store = self.install_review_store()
        first_tube = QPoint(180, self.panel.HEADER + 48)
        QTest.mouseClick(self.panel, Qt.LeftButton, pos=first_tube)
        self.assertEqual(store.reviews, {})
        self.panel.positions["demo-0"], self.panel.positions["demo-2"] = (
            self.panel.positions["demo-2"], self.panel.positions["demo-0"])
        QTest.mouseClick(self.panel, Qt.LeftButton, pos=first_tube)
        self.assertEqual(store.reviews, {"demo-2": 3})

    def test_click_and_open_menu_cannot_mark_a_new_task(self):
        store = self.install_review_store()
        point = QPoint(170, self.panel.HEADER + 2 * self.panel.ROW + 48)
        QTest.mouseClick(self.panel, Qt.RightButton, pos=point)
        menu = self.panel.row_menu
        self.addCleanup(menu.close)
        QTest.mousePress(self.panel, Qt.LeftButton, pos=point)
        data = [dict(r, last_started=50, updated_at=60) if r["id"] == "demo-2" else r for r in demo_rows()]
        store.receive({"instance_id": "test", "sequence": 2, "sessions": data})
        self.panel.update_rows(store.rows(), 1)
        QTest.mouseRelease(self.panel, Qt.LeftButton, pos=point)
        menu.actions()[0].trigger()
        menu.close()
        self.assertEqual(store.reviews, {})

    def test_reviewed_tube_is_empty_static_and_refills_when_unreviewed(self):
        self.install_review_store()
        row = self.panel.rows[2]
        motion = self.panel.motions[row["id"]]
        now = time.monotonic() + 1
        with patch("sessionglow.panel.time.monotonic", return_value=now):
            before = self.render()
            self.panel.mark_reviewed(row["id"], row["last_started"], True)
        with patch("sessionglow.panel.time.monotonic", return_value=now + 1):
            empty = self.render()
            self.assertEqual(motion.values(now + 1)[6], 0)
            self.assertEqual(motion.values(now + 1)[7], 0)
            self.assertEqual(motion.values(now + 1)[8], 0)
            self.assertEqual(motion.values(now + 1)[9], 1)
        y = self.panel.HEADER + 4 * self.panel.ROW + 48
        sample = empty.pixelColor(201, y)
        self.assertLess(max(sample.red(), sample.green(), sample.blue()), 55)
        tube = (38, y - 13, self.panel.width() - 76, 26)
        self.assertNotEqual(before.copy(*tube), empty.copy(*tube))
        with patch("sessionglow.panel.time.monotonic", return_value=now + 10):
            self.assertEqual(empty.copy(*tube), self.render().copy(*tube))
            self.panel.mark_reviewed(row["id"], row["last_started"], False)
        with patch("sessionglow.panel.time.monotonic", return_value=now + 11):
            restored = self.render().pixelColor(201, self.panel.HEADER + 2 * self.panel.ROW + 48)
            self.assertGreater(restored.green(), restored.blue())

    def test_undo_during_particle_dissolve_preserves_the_current_frame(self):
        self.install_review_store()
        now = time.monotonic() + 1
        point = QPoint(75, 13)
        with patch("sessionglow.panel.time.monotonic", return_value=now):
            self.panel.mark_reviewed("demo-2", 3, True, point)
        with patch("sessionglow.panel.time.monotonic", return_value=now + 0.35):
            before = self.render()
            self.panel.mark_reviewed("demo-2", 3, False)
            after = self.render()
            tube = (38, self.panel.HEADER + 2 * self.panel.ROW + 35, self.panel.width() - 76, 26)
            self.assertEqual(before.copy(*tube), after.copy(*tube))
            self.assertEqual(self.panel.review_effects["demo-2"][1], point)

    def test_review_click_feedback_stays_inside_selected_tube(self):
        self.install_review_store()
        now = time.monotonic() + 1
        with patch("sessionglow.panel.time.monotonic", return_value=now):
            self.panel.mark_reviewed("demo-2", 3, True)
        with patch("sessionglow.panel.time.monotonic", return_value=now + 0.15):
            feedback = self.render()
            self.panel.review_effects.clear()
            plain = self.render()
        for sid in self.panel.paint_order:
            tube = (38, round(self.panel.positions[sid] + 35), self.panel.width() - 76, 26)
            if sid == "demo-2":
                self.assertNotEqual(feedback.copy(*tube), plain.copy(*tube))
            else:
                self.assertEqual(feedback.copy(*tube), plain.copy(*tube))


if __name__ == "__main__":
    unittest.main()
