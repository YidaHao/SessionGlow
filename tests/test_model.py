import tempfile
import unittest
from pathlib import Path

from sessionglow.model import SessionStore
from sessionglow.motion import Motion, TARGETS


def row(sid="main", state="running", started=100, updated=110, parent=None):
    return {"id": sid, "parent_id": parent, "title": sid, "project": "/project",
            "state": state, "last_started": started, "updated_at": updated, "detail": ""}


def packet(rows, seq=1, instance="test", **kwargs):
    return {"instance_id": instance, "sequence": seq, "sessions": rows, **kwargs}


class SessionTest(unittest.TestCase):
    def test_mru_ignores_tools_and_heartbeats(self):
        store = SessionStore()
        store.receive(packet([row("a", started=100), row("b", started=200)]), 0)
        store.receive(packet([row("a", started=100, updated=300), row("b", started=200)], 2), 5)
        self.assertEqual([r["id"] for r in store.rows()], ["b", "a"])
        store.receive(packet([row("a", started=400, updated=400)], 3), 6)
        self.assertEqual([r["id"] for r in store.rows()], ["a", "b"])

    def test_every_unreviewed_state_precedes_newer_reviewed_sessions(self):
        store = SessionStore()
        rows = [row(state="done", started=1000, updated=1000)] + [
            row(state, state, started=100 - i) for i, state in enumerate(
                ("running", "done", "failed", "waiting", "unknown"))]
        store.receive(packet(rows), 0)
        store.set_reviewed("main", 1000, True, now=1)
        self.assertEqual([r["id"] for r in store.rows(limit=10, now=1)],
                         ["running", "done", "failed", "waiting", "unknown", "main"])
        self.assertEqual([r["id"] for r in store.rows(limit=5, now=1)],
                         ["running", "done", "failed", "waiting", "unknown"])
        # No connection or state priority can demote unreviewed rows.
        self.assertEqual([r["id"] for r in store.rows(limit=10, now=30)],
                         ["running", "done", "failed", "waiting", "unknown", "main"])

    def test_review_groups_keep_mru_and_undo_or_new_task_returns_to_top(self):
        store = SessionStore()
        rows = [row(str(i), "done", started=100 - i) for i in range(7)]
        store.receive(packet(rows), 0)
        store.set_reviewed("0", 100, True, now=1)
        store.set_reviewed("2", 98, True, now=1)
        self.assertEqual([r["id"] for r in store.rows(limit=10, now=1)], ["1", "3", "4", "5", "6", "0", "2"])
        self.assertEqual([r["id"] for r in store.rows(now=1)], ["1", "3", "4", "5", "6"])
        store.receive(packet(rows, seq=2), 2)
        self.assertEqual([r["id"] for r in store.rows(now=2)], ["1", "3", "4", "5", "6"])
        store.set_reviewed("0", 100, False, now=2)
        self.assertEqual([r["id"] for r in store.rows(now=2)], ["0", "1", "3", "4", "5"])
        store.receive(packet([row("2", "running", started=200, updated=200)], seq=3), 3)
        self.assertEqual(store.rows(now=3)[0]["id"], "2")

    def test_children_wait_and_run_belong_to_root(self):
        store = SessionStore()
        roots = [row(), row("other", started=50)]
        child = row("child", "waiting", parent="main")
        store.receive(packet(roots + [child]), 0)
        visible = store.rows(now=0)
        self.assertEqual(len(visible), 2)
        self.assertEqual(visible[0]["state"], "waiting")
        self.assertEqual(visible[0]["children"], 1)
        store.receive(packet(roots + [dict(child, state="done", updated_at=120)], 2), 1)
        self.assertEqual(store.rows(now=1)[0]["state"], "running")
        store.receive(packet([row(state="done", updated=130), dict(child, state="running", updated_at=125)], 3), 2)
        self.assertEqual(store.rows(now=2)[0]["state"], "running")

    def test_old_child_wait_does_not_override_new_task(self):
        store = SessionStore()
        store.receive(packet([row(started=300, updated=300), row("child", "waiting", parent="main")]), 0)
        self.assertEqual(store.rows(now=0)[0]["state"], "running")

    def test_sequences_multi_instance_and_stale_connection(self):
        store = SessionStore()
        store.receive(packet([row()], instance="a"), 0)
        self.assertFalse(store.receive(packet([row(state="done")], instance="a"), 1))
        store.receive(packet([row(updated=120)], instance="b"), 15)
        self.assertTrue(store.rows(now=22)[0]["connected"])
        self.assertFalse(store.rows(now=36)[0]["connected"])
        self.assertEqual(store.rows(now=36)[0]["state"], "running")

    def test_history_survives_restart_without_claiming_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "history.json"
            store = SessionStore(cache)
            store.receive(packet([row(state="failed")]), 0)
            store.save()
            restored = SessionStore(cache)
            result = restored.rows(now=1)[0]
            self.assertEqual(result["state"], "failed")
            self.assertFalse(result["connected"])
            self.assertEqual(result["last_started"], 100)

    def test_delete_and_malformed_payload(self):
        store = SessionStore()
        store.receive(packet([row()]), 0)
        self.assertFalse(store.receive(packet([dict(row(), state=[])], 2), 1))
        self.assertFalse(store.receive(packet([dict(row(), updated_at=float("nan"))], 2), 1))
        store.receive(packet([], 2, removed=["main"]), 2)
        self.assertEqual(store.rows(), [])

    def test_diagnostics_identify_separate_server_sources_and_expire(self):
        store = SessionStore()
        store.receive(packet([row()], source={"endpoint": "127.0.0.1:4096", "directory": "/demo", "pid": 10}), 0)
        store.receive(packet([row("other")], instance="managed", source={"endpoint": "127.0.0.1:39195", "directory": "/other"}), 5)
        self.assertEqual({s["endpoint"] for s in store.sources(now=6)}, {"127.0.0.1:4096", "127.0.0.1:39195"})
        self.assertEqual(len(store.sources(now=21)), 1)
        self.assertEqual(store.sources(now=26), [])


class MotionTest(unittest.TestCase):
    def test_all_transitions_start_at_exact_current_frame(self):
        motion = Motion(0)
        now = 0.0
        for state in ("running", "waiting", "failed", "done", "reviewed", "done", "reviewed", "running"):
            now += 0.21  # Interrupt previous transitions while they are still in flight.
            before = motion.values(now)
            phase, travel = motion.phase, motion.travel
            motion.change(state, now)
            self.assertEqual(before, motion.values(now))
            self.assertEqual((phase, travel), (motion.phase, motion.travel))
        self.assertEqual(motion.values(now + 1), TARGETS["running"])

    def test_failure_stops_particle_travel_and_green_has_no_electricity(self):
        motion = Motion(0)
        motion.change("failed", 0)
        motion.advance(1)
        before = motion.travel
        motion.advance(1.1)
        self.assertEqual(motion.travel, before)
        self.assertEqual(motion.values(1)[3], 0)
        motion.change("done", 2)
        values = motion.values(3)
        self.assertEqual(values[6], 0)
        self.assertEqual(values[7], 1)

    def test_reviewed_is_empty_without_light_liquid_or_particle_travel(self):
        motion = Motion(0)
        motion.change("done", 0)
        before = motion.values(1)
        motion.change("reviewed", 1)
        self.assertEqual(motion.values(1), before)
        self.assertEqual(motion.values(2), TARGETS["reviewed"])
        self.assertEqual(motion.values(2)[3:9], (0, 0, 0, 0, 0, 0))
        self.assertEqual(motion.values(2)[9], 1)
        motion.advance(2)
        phase, travel = motion.phase, motion.travel
        motion.advance(2.1)
        self.assertEqual((phase, travel), (motion.phase, motion.travel))
        motion.change("done", 3)
        self.assertEqual(motion.values(3), TARGETS["reviewed"])
        self.assertEqual(motion.values(4), TARGETS["done"])


class ReviewTest(unittest.TestCase):
    def test_review_heartbeat_restore_and_unread_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "sessions.json"
            store = SessionStore(cache)
            data = [row(state="done"), row("other", "failed", started=90)]
            store.receive(packet(data), 0)
            ordering = [r["id"] for r in store.rows(now=0)]
            self.assertTrue(store.set_reviewed("main", 100, True, now=1))
            store.receive(packet([row(state="done", updated=120)], 2), 2)
            store.save()
            restored = SessionStore(cache)
            self.assertEqual([r["id"] for r in restored.rows(now=3)], ["other", "main"])
            reviewed = restored.rows(now=3)[1]
            self.assertEqual(reviewed["state"], "reviewed")
            self.assertEqual(reviewed["agent_state"], "done")
            self.assertEqual(restored.sessions["main"]["state"], "done")
            self.assertFalse(reviewed["connected"])
            self.assertTrue(restored.set_reviewed("main", 100, False, now=4))
            restored.save()
            restored = SessionStore(cache)
            self.assertEqual(restored.rows()[0]["state"], "done")
            self.assertEqual([r["id"] for r in restored.rows()], ordering)

    def test_new_task_clears_review_even_if_running_update_was_missed(self):
        for state, started in (("running", 200), ("done", 200), ("running", 100)):
            with self.subTest(state=state, started=started):
                store = SessionStore()
                store.receive(packet([row(state="done")]), 0)
                store.set_reviewed("main", 100, True, now=1)
                store.receive(packet([row(state=state, started=started, updated=210)], 2), 2)
                self.assertEqual(store.reviews, {})
                store.receive(packet([row(state="done", started=started, updated=220)], 3), 3)
                self.assertEqual(store.rows()[0]["state"], "done")

    def test_stale_snapshot_cannot_clear_and_stale_click_cannot_set_review(self):
        store = SessionStore()
        store.receive(packet([row(state="done", updated=150)]), 0)
        store.set_reviewed("main", 100, True, now=1)
        store.receive(packet([row(updated=120)], instance="stale"), 2)
        self.assertEqual(store.rows()[0]["state"], "reviewed")
        store.receive(packet([row(state="done", started=200, updated=250)], 2), 3)
        self.assertFalse(store.set_reviewed("main", 100, True, now=4))
        self.assertFalse(store.set_reviewed("main", 100, False, now=4))
        self.assertEqual(store.rows()[0]["state"], "done")

    def test_only_terminal_main_sessions_can_be_reviewed(self):
        for state in ("running", "waiting", "unknown"):
            store = SessionStore()
            store.receive(packet([row(state=state)]), 0)
            self.assertFalse(store.set_reviewed("main", 100, True, now=1), state)
        store = SessionStore()
        store.receive(packet([row(), row("child", "done", parent="main")]), 0)
        self.assertFalse(store.set_reviewed("child", 100, True, now=1))
        self.assertFalse(store.set_reviewed("missing", 100, True))

    def test_failed_review_survives_heartbeat_restart_and_can_be_undone(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "history.json"
            store = SessionStore(cache)
            store.receive(packet([row(state="failed")]), 0)
            self.assertTrue(store.set_reviewed("main", 100, True, now=1))
            store.receive(packet([row(state="failed", updated=120)], 2), 2)
            store.save()
            restored = SessionStore(cache)
            self.assertEqual(restored.rows()[0]["state"], "reviewed")
            self.assertEqual(restored.rows()[0]["agent_state"], "failed")
            self.assertTrue(restored.set_reviewed("main", 100, False))
            self.assertEqual(restored.rows()[0]["state"], "failed")
            restored.set_reviewed("main", 100, True)
            restored.receive(packet([row(state="running", started=200, updated=200)]), 3)
            self.assertEqual(restored.reviews, {})
            self.assertEqual(restored.rows()[0]["state"], "running")

    def test_resumed_child_invalidates_review_and_blocks_review_until_done(self):
        store = SessionStore()
        main = row(state="done")
        store.receive(packet([main]), 0)
        store.set_reviewed("main", 100, True, now=1)
        child = row("child", "running", updated=120, parent="main")
        store.receive(packet([child], 2), 2)
        self.assertNotIn("main", store.reviews)
        self.assertEqual(store.rows(now=2)[0]["state"], "running")
        self.assertFalse(store.set_reviewed("main", 100, True, now=2))
        store.receive(packet([main, dict(child, state="done", updated_at=130)], 3), 3)
        self.assertEqual(store.rows(now=3)[0]["state"], "done")

    def test_markers_are_local_and_deleted_with_sessions(self):
        store = SessionStore()
        store.receive(packet([dict(row(state="done"), reviewed_task=100)]), 0)
        self.assertEqual(store.rows()[0]["state"], "done")
        self.assertFalse(store.receive(packet([row(state="reviewed")], 2), 1))
        store.set_reviewed("main", 100, True)
        store.receive(packet([], 2, removed=["main"]), 2)
        self.assertEqual(store.reviews, {})

    def test_old_cache_and_zero_task_stamp(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "history.json"
            store = SessionStore(cache)
            store.receive(packet([row(state="done", started=0)]), 0)
            store.save()
            restored = SessionStore(cache)
            self.assertEqual(restored.rows()[0]["state"], "done")
            self.assertTrue(restored.set_reviewed("main", 0, True))
            restored.save()
            self.assertEqual(SessionStore(cache).rows()[0]["state"], "reviewed")


if __name__ == "__main__":
    unittest.main()
