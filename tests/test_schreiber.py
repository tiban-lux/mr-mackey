"""One writer per data folder + healing without ping-pong (duplicate files in iCloud, 13.12.2026)."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import schreiber, storage, __main__ as m, einrichtung, briefing  # noqa: E402
from syllaai.storage import Store, read_json, write_json, write_md  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.st = Store(self.tmp / "SyllaAI")
        self.st.init("de")
        self.dev = "mac"
        p1 = mock.patch.object(m, "device_id", side_effect=lambda: self.dev)
        p2 = mock.patch.object(m, "device_name", side_effect=lambda: "Rechner-" + self.dev)
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def als(self, dev, rolle, now=None, uebernehmen=True):
        self.dev = dev
        return schreiber.pruefen(self.st, rolle, now=now, uebernehmen=uebernehmen)

    def kopien(self, n, alter_min=1, name="lage"):
        t = time.time() - alter_min * 60
        for i in range(n):
            p = self.st.system(f"{name}{i}.json")
            write_json(p, {"v": "original"})
            c = self.st.system(f"{name}{i} 2.json")
            write_json(c, {"v": "kopie"})
            os.utime(p, (t - 60, t - 60))
            os.utime(c, (t, t))


class TestAusweis(Base):
    def test_free_badge_is_taken_by_haupt_and_auto(self):
        self.assertTrue(self.als("pc", "haupt")["darf"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "pc")
        self.st.system("schreiber.json").unlink()
        self.assertTrue(self.als("mac", "auto")["darf"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "mac")

    def test_auto_never_writes_while_other_device_holds_fresh_badge(self):
        self.als("pc", "haupt")
        r = self.als("mac", "auto")
        self.assertFalse(r["darf"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "pc")   # badge untouched

    def test_two_haupt_devices_only_holder_writes_and_warns(self):
        self.als("pc", "haupt")
        r = self.als("mac", "haupt")
        self.assertFalse(r["darf"])
        self.assertIn("Zwei Geräte", r["warnung"])
        self.assertTrue(self.als("pc", "haupt")["darf"])

    def test_stale_badge_is_taken_over(self):
        self.als("pc", "haupt", now=datetime.now() - timedelta(hours=7))
        self.assertTrue(self.als("mac", "auto")["darf"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "mac")

    def test_zweit_never_writes(self):
        self.assertFalse(self.als("mac", "zweit")["darf"])
        self.assertFalse(self.st.system("schreiber.json").exists())

    def test_check_without_taking_writes_nothing(self):
        self.assertTrue(self.als("mac", "auto", uebernehmen=False)["darf"])
        self.assertFalse(self.st.system("schreiber.json").exists())

    def test_haupt_gets_badge_from_auto_holder_by_hand_over(self):
        self.als("mac", "auto")
        r = self.als("pc", "haupt")
        self.assertFalse(r["darf"])                                    # waits – never two writers
        self.assertEqual(r["grund"], "wartet_auf_uebergabe")
        self.assertTrue(self.st.system("schreiber_wunsch.json").exists())
        r = self.als("mac", "auto")                                     # holder's next run hands over
        self.assertFalse(r["darf"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "pc")
        self.assertTrue(self.als("pc", "haupt")["darf"])
        self.assertFalse(self.als("mac", "auto")["darf"])

    def test_conflict_copy_of_badge_older_seit_wins_on_every_device(self):
        write_json(self.st.system("schreiber.json"), {"geraet_id": "mac", "rolle": "auto", "seit": "2026-12-13T10:00:00",
                                                      "zuletzt": datetime.now().isoformat()})
        write_json(self.st.system("schreiber 2.json"), {"geraet_id": "pc", "rolle": "haupt", "seit": "2026-12-13T09:00:00",
                                                        "zuletzt": datetime.now().isoformat()})
        write_json(self.st.system("schreiber_wunsch.json"), {"geraet_id": "x", "zeit": "2000-01-01T00:00:00"})
        self.assertEqual(schreiber.lesen(self.st)["geraet_id"], "pc")
        self.assertFalse(self.als("mac", "auto", uebernehmen=False)["darf"])
        self.assertTrue(self.als("pc", "haupt", uebernehmen=False)["darf"])


class TestFullRun(Base):
    def test_reader_device_does_not_run_or_heal(self):
        self.als("pc", "haupt")
        write_json(self.st.system("lage.json"), {"a": 1})
        write_json(self.st.system("lage 2.json"), {"a": 2})
        self.dev = "mac"
        rep = m.full_run(mock.Mock(extra={"rolle": "auto"}), self.st, log=lambda *a: None, force=True)
        self.assertIn("liest nur", rep["uebersprungen"])
        self.assertTrue(self.st.system("lage 2.json").exists())          # a reader renames nothing
        self.assertFalse(self.st.system("letzter_lauf.json").exists())
        self.assertFalse(self.st.system("lock.json").exists())

    def test_hand_over_auto_to_haupt_through_full_run(self):
        """Mac (auto) holds the badge, PC (haupt) comes back: after one run on each the PC writes, the Mac reads."""
        self.als("mac", "auto")
        self.dev = "pc"
        rep = m.full_run(mock.Mock(extra={"rolle": "haupt"}), self.st, log=lambda *a: None, force=True)
        self.assertIn("liest nur", rep["uebersprungen"])
        self.dev = "mac"
        rep = m.full_run(mock.Mock(extra={"rolle": "auto"}), self.st, log=lambda *a: None, force=True)
        self.assertIn("übergeben", rep["uebersprungen"])
        self.assertEqual(read_json(self.st.system("schreiber.json"))["geraet_id"], "pc")
        self.assertTrue(self.als("pc", "haupt", uebernehmen=False)["darf"])
        self.assertFalse(self.als("mac", "auto", uebernehmen=False)["darf"])
        self.assertFalse(self.st.system("letzter_lauf.json").exists())          # neither run wrote anything else

    def test_jam_stops_both_devices_even_if_both_think_they_hold_the_badge(self):
        """Sync client of one device stuck: it does not see the other's badge and takes it after 6 h.
        Then copies pile up – and the brake stops every device from writing."""
        self.kopien(25)
        for dev, rolle in (("pc", "haupt"), ("mac", "auto")):
            self.dev = dev
            with mock.patch.object(schreiber, "pruefen", return_value={"darf": True, "grund": "inhaber", "inhaber": None, "warnung": None}):
                rep = m.full_run(mock.Mock(extra={"rolle": rolle}), self.st, log=lambda *a: None, force=True)
            self.assertIn("Sync-Stau", rep["uebersprungen"])
        self.assertEqual(len(storage.offene_kopien(self.st.root)), 25)      # nothing renamed, nothing lost
        self.assertFalse(self.st.system("letzter_lauf.json").exists())
        self.assertFalse(self.st.system("lock.json").exists())


class TestHeilen(Base):
    def test_patterns(self):
        co = storage.conflict_original
        self.assertEqual(co(Path("x/ki_state 10.json")).name, "ki_state.json")
        self.assertEqual(co(Path("x/ki_state 6(1).json")).name, "ki_state.json")
        self.assertEqual(co(Path("x/lage(1).json")).name, "lage.json")
        self.assertEqual(co(Path("x/kursprofil 3.md")).name, "kursprofil.md")
        self.assertIsNone(co(Path("x/2026-11-12_CEO Talks Posters (4).md")))
        self.assertIsNone(co(Path("x/2026-10-04_Sessions 1 & 2.md")))
        self.assertIsNone(co(Path("x/lage.json")))
        self.assertIsNone(co(Path("x/_konflikte/lage 2.json")))

    def test_real_course_file_with_number_is_never_touched(self):
        d = self.st.root / "3_kurse" / "K" / "dateien"
        write_md(d / "2026-11-12_CEO Talks Posters (4).md", {}, "x")
        write_md(d / "2026-11-12_CEO Talks Posters.md", {}, "y")
        storage.heal_conflicts(self.st.root)
        self.assertTrue((d / "2026-11-12_CEO Talks Posters (4).md").exists())

    def test_numbers_ten_and_windows_forms_are_healed(self):
        write_json(self.st.system("ki_state 10.json"), {"a": {"ok": True, "zeit": "2026-12-13T10:00"}})
        write_json(self.st.system("ki_state 6(1).json"), {"b": {"ok": True, "zeit": "2026-12-13T09:00"}})
        storage.heal_conflicts(self.st.root)
        self.assertEqual(set(read_json(self.st.system("ki_state.json"))), {"a", "b"})   # merged, nothing lost
        self.assertEqual(storage.offene_kopien(self.st.root), [])

    def test_user_content_merged_nothing_only_in_one_version_lost(self):
        p, c = self.st.system("anwesenheit.json"), self.st.system("anwesenheit 3.json")
        write_json(p, {"stand": "2026-12-10", "kurse": {"1": {"tage": 5}, "2": {"tage": 7}}})
        write_json(c, {"stand": "2026-12-11", "kurse": {"1": {"tage": 6}, "3": {"tage": 2}}})
        os.utime(p, (time.time() - 100, time.time() - 100))
        storage.heal_conflicts(self.st.root)
        d = read_json(p)
        self.assertEqual(d["stand"], "2026-12-11")
        self.assertEqual(d["kurse"], {"1": {"tage": 6}, "2": {"tage": 7}, "3": {"tage": 2}})
        self.assertTrue(any("anwesenheit 3" in x.name for x in (self.st.system("_konflikte")).iterdir()))

    def test_jam_renames_nothing_then_released_after_two_quiet_hours(self):
        self.kopien(25, alter_min=5)
        self.assertIsNotNone(storage.sturm(self.st.root))
        out = storage.heal_conflicts(self.st.root)
        self.assertIn("Sync-Stau", out[0])
        self.assertEqual(len(storage.offene_kopien(self.st.root)), 25)
        later = datetime.now() + timedelta(hours=2, minutes=1)
        self.assertIsNone(storage.sturm(self.st.root, later))
        storage.heal_conflicts(self.st.root, later)
        self.assertEqual(storage.offene_kopien(self.st.root), [])
        self.assertEqual(read_json(self.st.system("lage0.json")), {"v": "kopie"})        # newer copy taken

    def test_few_copies_are_no_jam(self):
        self.kopien(3)
        self.assertIsNone(storage.sturm(self.st.root))

    def test_retention(self):
        trash = self.st.system("_konflikte")
        trash.mkdir(parents=True)
        now = datetime(2026, 12, 31, 12, 0)

        def mk(name, days_ago, ext=".json"):
            t = now - timedelta(days=days_ago)
            (trash / f"{name}.{t:%Y%m%d-%H%M%S}{ext}").write_text("x")
        for i in range(7):                       # machine file: 7 fresh versions -> newest 5 stay
            mk("_system_lage", i * 0.1)
        mk("_system_state", 20)                  # machine file older than 14 days -> gone
        for i in range(12):                      # user file: 12 versions 100+ days old -> newest 10 stay
            mk("4_student_erledigt 2", 100 + i)
        mk("4_student_ableitungen", 30, ".md")   # user file 30 days -> stays
        storage.aufbewahren(self.st.root, now)
        names = [p.name for p in trash.iterdir()]
        self.assertEqual(sum(n.startswith("_system_lage.") for n in names), 5)
        self.assertFalse(any(n.startswith("_system_state.") for n in names))
        self.assertEqual(sum(n.startswith("4_student_erledigt") for n in names), 10)
        self.assertTrue(any(n.startswith("4_student_ableitungen.") for n in names))


class TestWarnung(Base):
    def test_more_than_a_handful_today_warns_in_dashboard_and_briefing(self):
        trash = self.st.system("_konflikte")
        trash.mkdir(parents=True)
        for i in range(6):
            (trash / f"_system_lage.{datetime.now():%Y%m%d}-0{i}0000.json").write_text("x")
        self.assertEqual(storage.konflikte_heute(self.st.root), 6)
        with mock.patch("syllaai.config.load", return_value=None):
            w = einrichtung.sync_warnungen(self.st, date.today())
        self.assertTrue(any(x["art"].startswith("sync_konflikte") for x in w), w)
        write_json(self.st.system("settings.json"), {"language": "de"})
        write_json(self.st.system("lage.json"), {"courses": [], "tasks": []})
        text = briefing.build(self.st, save=False)["text"]
        self.assertIn("Cloud-Ordner", text)

    def test_five_or_fewer_no_warning(self):
        trash = self.st.system("_konflikte")
        trash.mkdir(parents=True)
        for i in range(5):
            (trash / f"_system_lage.{datetime.now():%Y%m%d}-0{i}0000.json").write_text("x")
        with mock.patch("syllaai.config.load", return_value=None):
            self.assertEqual(einrichtung.sync_warnungen(self.st, date.today()), [])


if __name__ == "__main__":
    unittest.main()
