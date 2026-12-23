"""Compact Qt panel: all light stays inside the floating window."""

import math
import time
from pathlib import Path

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import (QColor, QFont, QIcon, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap, QRadialGradient)
from PyQt5.QtWidgets import (QActionGroup, QApplication, QDialog, QDialogButtonBox,
                             QFormLayout, QMenu, QSlider, QSpinBox, QSystemTrayIcon, QWidget)

from .motion import Motion, wave


LABELS = {"unknown": "待机", "running": "进行中", "failed": "任务失败", "done": "已完成",
          "waiting": "待确认", "reviewed": "✓ 已审阅"}


def color(rgb, alpha=255):
    return QColor(*(round(max(0, min(255, v))) for v in rgb[:3]), round(max(0, min(255, alpha))))

def font(size, weight=QFont.Normal):
    result = QFont("Noto Sans CJK SC", size)
    result.setWeight(weight)
    return result


class Panel(QWidget):
    HEADER = 76
    ROW = 91
    REORDER_SECONDS = 0.8

    def __init__(self, settings, save_settings, demo=False, review_session=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint)
        self.settings, self.save_settings = settings, save_settings
        self.demo = demo
        self.review_session = review_session
        self.review_effects = {}
        self.pressed_tube = None
        self.row_menu = None
        self.rows = []
        self.motions = {}
        self.connections = 0
        self.origin_time = time.monotonic()
        self.drag = None
        self.positions = {}
        self.row_opacities = {}
        self.row_transitions = {}
        self.departing = {}
        self.paint_order = []
        self.setWindowTitle("SessionGlow")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, settings["always_on_top"])
        self.resize(420, self.HEADER + settings["max_sessions"] * self.ROW + 48)
        self.restore_position()
        self.make_tray()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.frame)
        self.timer.start(round(1000 / settings["fps"]))

    def restore_position(self):
        available = QApplication.primaryScreen().availableGeometry()
        point = self.settings.get("position")
        if isinstance(point, list) and len(point) == 2 and all(type(v) is int for v in point):
            candidate = QPointF(*point).toPoint()
            if any(s.availableGeometry().contains(candidate) for s in QApplication.screens()):
                self.move(candidate)
                return
        self.move(available.right() - self.width() - 24, available.top() + 64)

    def make_tray(self):
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#74c9ff"), 2))
        painter.setBrush(QColor("#101b2e"))
        painter.drawRoundedRect(QRectF(3, 9, 26, 14), 6, 6)
        painter.drawLine(8, 16, 24, 16)
        painter.end()
        self.setWindowIcon(QIcon(pixmap))
        self.tray = QSystemTrayIcon(QIcon(pixmap), self)
        self.tray.setToolTip("SessionGlow · OpenCode 会话状态")
        self.menu = QMenu()
        self.menu.addAction("显示 / 隐藏面板", self.toggle)
        self.top_action = self.menu.addAction("始终置顶")
        self.top_action.setCheckable(True)
        self.top_action.setChecked(self.settings["always_on_top"])
        self.top_action.toggled.connect(self.set_top)
        counts = self.menu.addMenu("显示会话数")
        group = QActionGroup(self)
        for count in (3, 5, 7, 10):
            action = counts.addAction(str(count))
            action.setCheckable(True)
            action.setChecked(count == self.settings["max_sessions"])
            group.addAction(action)
            action.triggered.connect(lambda _, n=count: self.set_count(n))
        self.menu.addAction("外观设置…", self.preferences)
        self.menu.addSeparator()
        self.menu.addAction("退出 SessionGlow", QApplication.instance().quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(lambda reason: self.toggle() if reason == QSystemTrayIcon.Trigger else None)
        if QApplication.platformName() != "offscreen":
            self.tray.show()

    def preferences(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("SessionGlow 外观")
        form = QFormLayout(dialog)
        count = QSpinBox()
        count.setRange(1, 12)
        count.setValue(self.settings["max_sessions"])
        fps = QSpinBox()
        fps.setRange(10, 60)
        fps.setValue(self.settings["fps"])
        opacity = QSlider(Qt.Horizontal)
        opacity.setRange(65, 100)
        opacity.setValue(round(self.settings["opacity"] * 100))
        intensity = QSlider(Qt.Horizontal)
        intensity.setRange(20, 120)
        intensity.setValue(round(self.settings["intensity"] * 100))
        for label, widget in (("会话数量", count), ("动画帧率", fps), ("面板不透明度", opacity), ("动效强度", intensity)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec_():
            self.settings.update(fps=fps.value(), opacity=opacity.value() / 100, intensity=intensity.value() / 100)
            self.set_count(count.value())
            self.timer.setInterval(round(1000 / self.settings["fps"]))

    def set_top(self, enabled):
        self.settings["always_on_top"] = enabled
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        if visible:
            self.show()
        self.save_settings()

    def set_count(self, count):
        self.settings["max_sessions"] = count
        self.resize(420, self.HEADER + count * self.ROW + 48)
        self.save_settings()
        self.update()

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def showEvent(self, event):
        # Reopening the panel must not integrate all the time spent hidden.
        now = time.monotonic()
        for motion in self.motions.values():
            motion.last = now
        super().showEvent(event)

    def closeEvent(self, event):
        self.hide()
        event.ignore()

    def update_rows(self, rows, connections):
        rows = rows[:self.settings["max_sessions"]]
        if rows == self.rows and connections == self.connections:
            return
        now = time.monotonic()
        self.advance_layout(now)
        initial = not self.motions and not self.isVisible()
        incoming = {row["id"] for row in rows}
        for row in self.rows:
            if row["id"] not in incoming:
                self.departing[row["id"]] = row
        self.rows, self.connections = rows, connections
        for index, row in enumerate(rows):
            sid = row["id"]
            target_y = self.HEADER + index * self.ROW
            self.departing.pop(sid, None)
            if sid not in self.motions:
                self.motions[sid] = Motion(now)
                self.positions[sid] = target_y if initial else self.HEADER + self.settings["max_sessions"] * self.ROW
                self.row_opacities[sid] = 1.0 if initial else 0.0
                self.paint_order.append(sid)
            self.motions[sid].change(row["state"], now)
            self.move_row(sid, target_y, 1.0, now)
        for sid in self.departing:
            self.move_row(sid, self.HEADER + self.settings["max_sessions"] * self.ROW, 0.0, now)
        retained = {r["id"]: r for r in rows} | self.departing
        self.review_effects = {key: value for key, value in self.review_effects.items()
                               if key in retained and now - value[0] < 0.9
                               and retained[key]["state"] in ("done", "failed", "reviewed")}
        if self.isVisible():
            self.update()

    def move_row(self, sid, y, opacity, now):
        target = (y, opacity)
        previous = self.row_transitions.get(sid)
        if previous and previous[1] == target:
            return  # Heartbeats and state updates must not restart a move.
        current = (self.positions[sid], self.row_opacities[sid])
        if current != target:
            self.row_transitions[sid] = (current, target, now)
        else:
            self.row_transitions.pop(sid, None)

    def advance_layout(self, now):
        for sid, (start, target, since) in list(self.row_transitions.items()):
            t = min(1, max(0, (now - since) / self.REORDER_SECONDS))
            blend = t * t * t * (t * (t * 6 - 15) + 10)
            self.positions[sid], self.row_opacities[sid] = (
                target if t == 1 else tuple(a + (b - a) * blend for a, b in zip(start, target)))
            if t == 1:
                del self.row_transitions[sid]
                if sid in self.departing and target[1] == 0:
                    del self.departing[sid]
                    del self.positions[sid]
                    del self.row_opacities[sid]
                    del self.motions[sid]
                    self.review_effects.pop(sid, None)
                    self.paint_order.remove(sid)

    def frame(self):
        if not self.isVisible() or not (self.rows or self.departing):
            return
        now = time.monotonic()
        self.advance_layout(now)
        for motion in self.motions.values():
            motion.advance(now)
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        panel = QRectF(8, 8, self.width() - 16, self.height() - 16)
        painter.setPen(Qt.NoPen)
        for spread in range(7, 0, -1):
            painter.setBrush(QColor(0, 0, 0, 5))
            painter.drawRoundedRect(panel.adjusted(-spread, -spread / 2, spread, spread), 17, 17)
        background = QLinearGradient(panel.topLeft(), panel.bottomRight())
        alpha = round(self.settings["opacity"] * 255)
        background.setColorAt(0, QColor(18, 25, 38, alpha))
        background.setColorAt(1, QColor(9, 14, 24, alpha))
        painter.setBrush(background)
        painter.setPen(QPen(QColor(103, 147, 177, 65), 1))
        painter.drawRoundedRect(panel, 14, 14)
        painter.setPen(QPen(QColor(97, 183, 219, 85), 1))
        painter.drawLine(29, 9, 103, 9)
        painter.setFont(font(12, QFont.DemiBold))
        painter.setPen(QColor("#e0e9f1"))
        painter.drawText(QRectF(26, 19, 245, 25), "SESSION / GLOW")
        painter.setFont(font(8))
        painter.setPen(QColor("#7c8c9f"))
        subtitle = "动效预览 · 未审阅优先" if self.demo else "OPENCODE   /   未审阅优先"
        painter.drawText(QRectF(27, 44, 300, 20), subtitle)
        painter.setFont(font(13))
        painter.setPen(QColor("#8496aa"))
        painter.drawText(QRectF(337, 21, 25, 25), Qt.AlignCenter, "···")
        painter.drawText(QRectF(369, 21, 25, 25), Qt.AlignCenter, "−")
        now = time.monotonic()
        self.advance_layout(now)
        painter.save()
        painter.setClipRect(QRectF(18, self.HEADER - 3, self.width() - 36,
                                  self.settings["max_sessions"] * self.ROW + 3))
        if not self.departing:
            for index in range(len(self.rows), self.settings["max_sessions"]):
                self.draw_empty(painter, index, self.HEADER + index * self.ROW)
        drawable = {r["id"]: r for r in self.rows} | self.departing
        # Keep stacking order across a move and its reversal. Switching draw
        # order mid-crossing would visibly snap the overlapping row contents.
        for sid in self.paint_order:
            if sid not in drawable:
                continue
            painter.save()
            painter.setOpacity(self.row_opacities[sid])
            self.draw_row(painter, drawable[sid], self.positions[sid], now)
            painter.restore()
        painter.restore()
        footer_y = self.height() - 34
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#50cea9" if self.connections else "#64748b"))
        painter.drawEllipse(QPointF(29, footer_y + 5), 2.5, 2.5)
        painter.setFont(font(8))
        painter.setPen(QColor("#8b9caf"))
        text = f"{self.connections} 个连接" if self.connections else "等待 OpenCode 连接"
        if self.demo:
            text = "演示数据"
        painter.drawText(QRectF(39, footer_y - 5, 225, 19), text)
        painter.setPen(QColor("#546579"))
        painter.drawText(QRectF(269, footer_y - 5, 120, 19), Qt.AlignRight, f"{len(self.rows):02d} / {self.settings['max_sessions']:02d}")
        painter.end()

    def draw_empty(self, painter, index, y):
        painter.setPen(QPen(QColor(97, 134, 160, 28), 1, Qt.DashLine))
        painter.setBrush(QColor(8, 13, 21, 30))
        painter.drawRoundedRect(QRectF(23, y, self.width() - 46, self.ROW - 10), 8, 8)
        painter.setFont(font(9))
        painter.setPen(QColor("#425369"))
        painter.drawText(QRectF(38, y + 24, 330, 24), Qt.AlignCenter,
                         "发起一个 OpenCode 任务，让灯管亮起" if index == 0 else "等待会话")

    def draw_row(self, painter, row, y, now):
        motion = self.motions[row["id"]]
        values = motion.values(now)
        rgb = values[:3]
        painter.save()
        painter.setBrush(QColor(6, 12, 21, 95))
        painter.setPen(QPen(color(rgb, 24), 1))
        painter.drawRoundedRect(QRectF(23, y, self.width() - 46, self.ROW - 10), 8, 8)
        painter.setFont(font(10, QFont.Medium))
        title = painter.fontMetrics().elidedText(row["title"], Qt.ElideRight, 249)
        painter.setPen(QColor("#d3dee9"))
        painter.drawText(QRectF(37, y + 7, 250, 22), Qt.AlignVCenter, title)
        painter.setFont(font(8))
        painter.setPen(color(rgb, 225))
        painter.drawText(QRectF(289, y + 8, 91, 20), Qt.AlignRight | Qt.AlignVCenter, LABELS[row["state"]])
        tube = QRectF(38, y + 35, self.width() - 76, 26)
        self.draw_tube(painter, tube, motion, values, now)
        self.draw_review_effect(painter, tube, row["id"], now)
        painter.setFont(font(7))
        painter.setPen(QColor("#748598"))
        project = Path(row["project"]).name if row["project"] else row["id"][:12]
        extra = row.get("detail", "")
        if not row["connected"]:
            extra = "连接中断 · 上次状态"
        elif row.get("children"):
            extra = f"{row['children']} 个子任务" + (" · " + extra if extra else "")
        elif self.review_session and row["state"] in ("done", "failed", "reviewed"):
            extra = "右键可标记未审阅" if row["state"] == "reviewed" else "点击灯管标记已审阅"
        painter.drawText(QRectF(38, y + 63, 165, 14), painter.fontMetrics().elidedText(project, Qt.ElideRight, 165))
        painter.drawText(QRectF(202, y + 63, 179, 14), Qt.AlignRight,
                         painter.fontMetrics().elidedText(extra, Qt.ElideRight, 179))
        painter.restore()

    def draw_tube(self, painter, rect, motion, values, now):
        rgb, amp, _, jitter, particles, liquid, brightness, empty = values[:3], *values[3:]
        intensity = self.settings["intensity"]
        clock = now - self.origin_time
        painter.save()
        # A restrained exterior glow; bright effects are clipped to the cavity.
        for width, alpha in ((9, 4), (5, 8), (2, 19)):
            painter.setPen(QPen(color(rgb, alpha * brightness * intensity), width))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 11, 11)
        shell = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        shell.setColorAt(0, QColor(68, 83, 102, 180))
        shell.setColorAt(0.13, QColor(16, 25, 37, 250))
        shell.setColorAt(0.65, QColor(6, 11, 19, 255))
        shell.setColorAt(1, QColor(45, 60, 78, 230))
        painter.setBrush(shell)
        painter.setPen(QPen(color(rgb, 75), 0.8))
        painter.drawRoundedRect(rect, 10, 10)
        cavity = rect.adjusted(5, 3, -5, -3)
        clip = QPainterPath()
        clip.addRoundedRect(cavity, 7, 7)
        painter.save()
        painter.setClipPath(clip, Qt.IntersectClip)
        glow = QRadialGradient(cavity.center(), cavity.width() * 0.55)
        glow.setColorAt(0, color(rgb, 20 * brightness * intensity))
        glow.setColorAt(1, color(rgb, 0))
        painter.fillRect(cavity, glow)
        water_opacity = liquid
        if water_opacity > 0.001:
            # Reviewing dissolves liquid throughout the cavity, not by draining
            # the waterline. Keep it green until the last particles disappear.
            water_rgb = tuple(component + (green - component) * empty
                              for component, green in zip(rgb, (53, 221, 160)))
            fill_ratio = min(1, liquid + empty)
            level = cavity.bottom() - cavity.height() * fill_ratio
            fill = QPainterPath(QPointF(cavity.left(), cavity.bottom()))
            for i in range(65):
                x = i / 64
                surface = level + math.sin(x * 9 + motion.phase * 1.5) * (1 - fill_ratio) * 2
                fill.lineTo(cavity.left() + x * cavity.width(), surface)
            fill.lineTo(cavity.right(), cavity.bottom())
            fill.closeSubpath()
            water = QLinearGradient(cavity.topLeft(), cavity.bottomLeft())
            water.setColorAt(0, color(water_rgb, 205 * water_opacity))
            water.setColorAt(0.5, color(water_rgb, 117 * water_opacity))
            water.setColorAt(1, color(water_rgb, 185 * water_opacity))
            painter.setPen(Qt.NoPen)
            painter.setBrush(water)
            painter.drawPath(fill)
            painter.save()
            painter.setClipPath(fill, Qt.IntersectClip)
            for band in range(3):
                ribbon = QPainterPath()
                for i in range(65):
                    x = i / 64
                    py = cavity.center().y() + math.sin(x * 8 + motion.phase + band * 2) * 5
                    point = QPointF(cavity.left() + x * cavity.width(), py)
                    ribbon.moveTo(point) if i == 0 else ribbon.lineTo(point)
                painter.setPen(QPen(QColor(168, 255, 218, round(15 * water_opacity)), 3 + band * 2))
                painter.drawPath(ribbon)
            painter.restore()
        electric = (1 - liquid) * (1 - empty)
        # Amplitude already eases between states: the extra strands and free
        # particles fade with it instead of popping on/off at a state boundary.
        activity = min(1, max(0, amp / 0.48))

        def point(x, strand=0):
            phase = motion.phase * (1, -0.78, 1.17, -1.04, 0.67)[strand] + strand * 2.2
            scale = (1, 0.9, 0.76, 1.08, 0.63)[strand]
            return QPointF(cavity.left() + x * cavity.width(), cavity.center().y()
                           + wave(x, phase, clock + strand * 0.7, amp * scale, jitter)
                           * cavity.height() * 0.7 * intensity)

        # Dust-like sparks occupy the depth of the whole cavity, drifting
        # independently of the current. Edge fades hide their wraparound.
        field = activity * particles * electric
        if field > 0.001:
            painter.setPen(Qt.NoPen)
            for i in range(38):
                seed = i * 2.39996323
                direction = 1 if i % 3 else -1
                x = (i * 0.61803398875 + direction * motion.travel * (0.32 + (i % 5) * 0.13)) % 1
                lane = (i * 0.41421356) % 1
                drift = math.sin(motion.phase * 0.8 + seed) * 0.085
                tremor = math.sin(clock * 23 + seed) * jitter * 0.045
                y = 0.14 + lane * 0.72 + (drift + tremor) * intensity
                p = QPointF(cavity.left() + x * cavity.width(), cavity.top() + y * cavity.height())
                edge = min(1, x * 12, (1 - x) * 12)
                shimmer = 0.7 + 0.3 * math.sin(motion.phase + seed) ** 2
                strength = field * edge * shimmer
                radius = 0.5 + (i % 4) * 0.13
                painter.setBrush(color(rgb, 24 * strength))
                painter.drawEllipse(p, radius * 3, radius * 3)
                painter.setBrush(color(rgb, 185 * strength))
                painter.drawEllipse(p, radius, radius)

        if electric > 0.001:
            # Different phases/directions make the strands weave across one
            # another; four colored currents sit behind the primary laser.
            for strand in (4, 3, 2, 1, 0):
                weight = 1 if strand == 0 else activity * 0.72
                if weight < 0.001:
                    continue
                path = QPainterPath()
                for i in range(65):
                    p = point(i / 64, strand)
                    path.moveTo(p) if i == 0 else path.lineTo(p)
                strokes = (((4 + 2 * activity, 34), (1.5 + 0.8 * activity, 165),
                            (0.65 + 0.35 * activity, 225)) if strand == 0 else ((4.5, 30), (1.35, 180)))
                for width, alpha in strokes:
                    painter.setBrush(Qt.NoBrush)
                    tint = (215, 244, 255) if strand == 0 and width <= 1 else rgb
                    painter.setPen(QPen(color(tint, alpha * electric * brightness * weight), width))
                    painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        for i in range(19 if particles * electric > 0.001 else 0):
            x = (i * 0.61803398875 + motion.travel * (0.65 + (i % 4) * 0.13)) % 1
            p = point(x)
            if i % 5 and activity > 0:
                other = point(x, i % 5)
                p += (other - p) * activity
            edge = min(1, x * 16, (1 - x) * 16)
            strength = edge * (0.35 + 0.65 * math.sin(math.pi * x)) * particles * electric
            painter.setBrush(color(rgb, 32 * strength))
            painter.drawEllipse(p, 3.4, 3.4)
            painter.setBrush(QColor(232, 252, 255, round(220 * strength)))
            painter.drawEllipse(p, 0.8 + (i % 3) * 0.16, 0.8 + (i % 3) * 0.16)
        painter.restore()
        painter.setPen(QPen(QColor(211, 231, 243, 38), 0.8))
        painter.drawLine(QPointF(rect.left() + 14, rect.top() + 3), QPointF(rect.right() - 14, rect.top() + 3))
        for x in (rect.left() - 1, rect.right() - 5):
            painter.setBrush(QColor("#354253"))
            painter.setPen(QPen(QColor("#576779"), 0.6))
            painter.drawRoundedRect(QRectF(x, rect.top() + 7, 6, 12), 2, 2)
        painter.restore()

    def draw_review_effect(self, painter, rect, sid, now):
        effect = self.review_effects.get(sid)
        if effect is None:
            return
        started, point, _ = effect
        elapsed = now - started
        if not 0 <= elapsed < 0.9:
            return
        progress = self.motions[sid].values(now)[9]
        if not 0 < progress < 1:
            return
        painter.save()
        cavity = rect.adjusted(5, 3, -5, -3)
        clip = QPainterPath()
        clip.addRoundedRect(cavity, 7, 7)
        painter.setClipPath(clip, Qt.IntersectClip)
        painter.setPen(Qt.NoPen)
        strength = math.sin(math.pi * progress) ** 0.8
        # Fixed seeds tied to the continuous empty parameter let an interrupted
        # undo gather the same droplets back without changing their positions.
        origin_x = rect.left() + point.x()
        for i in range(88):
            seed = i * 2.39996323
            x = cavity.left() + ((i % 22 + 0.5 + 0.22 * math.sin(seed)) / 22) * cavity.width()
            y = cavity.top() + ((i // 22 + 0.5 + 0.18 * math.cos(seed)) / 4) * cavity.height()
            direction = -1 if x < origin_x else 1
            x += progress * (direction * (9 + i % 11) + math.sin(seed) * 8)
            y += progress * math.cos(seed) * (5 + i % 7)
            radius = (1.1 + i % 4 * 0.28) * (1 - progress * 0.6)
            center = QPointF(x, y)
            painter.setBrush(QColor(68, 242, 173, round(35 * strength)))
            painter.drawEllipse(center, radius * 2.2, radius * 2.2)
            painter.setBrush(QColor(118 + i % 3 * 22, 250, 189 + i % 3 * 12, round(230 * strength)))
            painter.drawEllipse(center, radius, radius)
        painter.restore()

    def row_at(self, point, tube_only=False):
        # Hit-test actual animated positions, including during row reordering.
        if not self.HEADER <= point.y() < self.HEADER + self.settings["max_sessions"] * self.ROW:
            return None
        active = {row["id"]: row for row in self.rows}
        for sid in reversed(self.paint_order):
            if self.row_opacities[sid] < 0.1:
                continue
            y = self.positions[sid]
            rect = (QRectF(38, y + 35, self.width() - 76, 26) if tube_only
                    else QRectF(23, y, self.width() - 46, self.ROW - 10))
            if rect.contains(QPointF(point)):
                # A departing row is visual-only and shields rows underneath
                # from a click meant for the fading old result.
                return active.get(sid) if self.row_opacities[sid] >= 0.5 else None
        return None

    def mark_reviewed(self, sid, task_started, reviewed, point=None):
        row = next((r for r in self.rows if r["id"] == sid), None)
        expected = ("done", "failed") if reviewed else ("reviewed",)
        if (not self.review_session or not row or row["state"] not in expected
                or row.get("last_started", 0) != task_started):
            return False
        rows = self.review_session(sid, task_started, reviewed)
        if rows is None:
            return False
        target = "reviewed" if reviewed else row.get("agent_state", "done")
        now = time.monotonic()
        # Set the outgoing row's final state too, so its dissolve animation
        # remains visible when the model replaces it with an unreviewed row.
        self.rows = [dict(r, state=target, reviewed=reviewed) if r["id"] == sid else r for r in self.rows]
        self.motions[sid].change(target, now)
        self.update_rows(rows, self.connections)
        previous = self.review_effects.get(sid)
        if previous and now - previous[0] < 0.9:
            point = previous[1]
        self.review_effects[sid] = (now, point or QPointF((self.width() - 76) / 2, 13), reviewed)
        self.update()
        return True

    def open_row_menu(self, row, position):
        if not self.review_session or row["state"] not in ("done", "failed", "reviewed"):
            return
        if self.row_menu:
            self.row_menu.close()
            self.row_menu.deleteLater()
        menu = self.row_menu = QMenu(self)
        reviewed = row["state"] != "reviewed"
        label = "标记为已审阅" if reviewed else f"标记为未审阅（恢复{LABELS[row.get('agent_state', 'done')]}）"
        action = menu.addAction(label)
        action.triggered.connect(lambda: self.mark_reviewed(row["id"], row.get("last_started", 0), reviewed))
        menu.popup(position)

    def mousePressEvent(self, event):
        self.pressed_tube = None
        if event.button() == Qt.RightButton:
            row = self.row_at(event.pos())
            if row:
                self.open_row_menu(row, event.globalPos())
            return
        if event.button() != Qt.LeftButton:
            return
        if QRectF(366, 17, 32, 32).contains(event.pos()):
            self.hide()
        elif QRectF(333, 17, 32, 32).contains(event.pos()):
            self.menu.popup(event.globalPos())
        elif event.pos().y() < self.HEADER:
            self.drag = event.globalPos() - self.frameGeometry().topLeft()
        else:
            row = self.row_at(event.pos(), tube_only=True)
            if row and row["state"] in ("done", "failed") and self.review_session:
                self.pressed_tube = (row["id"], row.get("last_started", 0), event.pos())

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.move(event.globalPos() - self.drag)
            return
        row = self.row_at(event.pos())
        clickable = row and row["state"] in ("done", "failed", "reviewed") and self.review_session
        self.setCursor(Qt.PointingHandCursor if clickable and self.row_at(event.pos(), tube_only=True) else Qt.ArrowCursor)
        if row:
            hint = ("右键选择“标记为未审阅”" if row["state"] == "reviewed" else "点击灯管标记为已审阅") if clickable else ""
            self.setToolTip(f"{row['title']}\n{row['project']}\n{row['id']}\n{row.get('detail', '')}\n{hint}".rstrip())
        else:
            self.setToolTip("拖动标题栏移动面板")

    def mouseReleaseEvent(self, event):
        pressed, self.pressed_tube = self.pressed_tube, None
        if self.drag is not None:
            self.drag = None
            self.settings["position"] = [self.x(), self.y()]
            self.save_settings()
        elif pressed and event.button() == Qt.LeftButton:
            sid, task_started, start = pressed
            row = self.row_at(event.pos(), tube_only=True)
            if (row and row["id"] == sid
                    and (event.pos() - start).manhattanLength() <= QApplication.startDragDistance()):
                local = QPointF(event.pos()) - QPointF(38, self.positions[sid] + 35)
                self.mark_reviewed(sid, task_started, True, local)
