"""Tests for the setup state, the self-check, `syllaai doctor` and the gaps new users ran into (01.12.2026):
"Projects" and "Learn" were missing from the menu without a word, the refresh button did nothing while the first run
was still working, the school calendar was not found, a subject with "info" in its name was treated as the info course.
No Canvas, no Claude.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import analyze, app, config as cfgmod, crawl, dashboard, doctor, einrichtung, ki, kontext  # noqa: E402
from syllaai.storage import Store, read_json, write_json, write_md  # noqa: E402

TODAY = date(2026, 11, 28)
LONG = "## Folie 1\n" + "Supply and demand meet at the equilibrium price. " * 40


class Base(unittest.TestCase):
    """A new user's folder right after Canvas was fetched: two courses with a syllabus and slides, an info course with
    a calendar file – and nothing read by the AI yet."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        p = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")
        p.start()
        self.addCleanup(p.stop)
        st = self.st = Store(self.tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de", "layer2": {"university": "LSB", "programme": "BIB", "year": 3},
                                                "technik": {"chrome": False}})
        courses = {}
        for cid, name in ((100, "Micro"), (200, "Marketing")):
            d = st.course_dir(name)
            (d / "dateien").mkdir(parents=True, exist_ok=True)
            write_md(d / "syllabus.md", {"kurs": name}, "Grading: Final 60 %, Team Project 40 %")
            write_md(d / "dateien" / "2026-09-14_Session 1.md", {"canvas_id": cid * 10, "typ": "pptx"}, LONG)
            courses[str(cid)] = {"name": name, "info": False, "dir": st.rel(d)}
            write_json(st.raw(str(cid), "assignment_groups.json"), [])
            write_json(st.raw(str(cid), "events.json"), [{"title": "Class", "start_at": "2026-09-14T09:00:00+02:00", "end_at": "2026-09-14T11:00:00+02:00"}])
        self.guide = st.uni_dir("LSB") / "student_guide"
        (self.guide / "dateien").mkdir(parents=True, exist_ok=True)
        write_md(self.guide / "dateien" / "2026-09-05_BIB3 - Academic Year 1.md", {"canvas_id": 1, "typ": "pdf"}, "Autumn break 31 Oct – 8 Nov")
        courses["811"] = {"name": "BIB - Student Guide", "info": True, "dir": st.rel(self.guide)}
        st.save_state({"courses": courses})

    def lauf(self, abbruch=None):
        ks = read_json(self.st.system("ki_state.json"), {}) or {}
        ks["_lauf"] = {"zeit": "2026-11-28T10:00:00", "abbruch": abbruch, "hinweis": None}
        write_json(self.st.system("ki_state.json"), ks)

    def alles_gelesen(self):
        """What a finished first run leaves behind."""
        write_json(self.st.root / "2_hochschule" / "LSB" / "kalender.json", {"quelle": "x", "gilt_fuer": "BIB3", "zeitraeume": [
            {"art": "pruefungen", "von": "2027-01-11", "bis": "2027-01-22", "name": "Finals"}]})
        write_json(self.st.system("kursregeln.json"), {c: {"pruefungen": [], "gewichte_syllabus": {"Final": 60, "Team Project": 40}} for c in ("100", "200")})
        write_json(self.st.system("projekte.json"), {"projekte": [
            {"id": f"c{c}-x", "course_id": c, "task_id": None, "titel": "Team Project", "frist": "2026-12-15", "schritte": []} for c in (100, 200)]})
        for cid, name in ((100, "Micro"), (200, "Marketing")):
            d = self.st.course_dir(name) / "lernen"
            write_json(d / "quellen.json", {"kurssprache": "en", "quellen": [{"datei": "2026-09-14_Session 1.md", "art": "vorlesung", "titel": "S1", "nummer": "1"}]})
            write_json(d / "kapitel" / ("f" + ki._slug("2026-09-14_Session 1.md") + ".json"), {"id": "x", "datei": "2026-09-14_Session 1.md", "titel": ["a", "a"], "kurz": [], "karten": []})
            write_json(d / "lernstoff.json", {"course_id": cid, "kurs": name, "sprachen": ["en", "de"], "kapitel": [
                {"id": "x", "kapitel": 1, "datei": "2026-09-14_Session 1.md", "titel": ["a", "a"], "kurz": [], "karten": [], "pipeline": True}]})


class TestStand(Base):
    def test_new_user_sees_what_is_not_read_yet(self):
        e = einrichtung.stand(self.st, laeuft=False)
        self.assertFalse(e["fertig"])
        B = e["bausteine"]
        self.assertEqual((B["kursregeln"]["zustand"], B["kursregeln"]["offen"], B["kursregeln"]["gesamt"]), ("wartet", 2, 2))
        self.assertEqual((B["lernen"]["zustand"], B["lernen"]["offen"], B["lernen"]["gesamt"]), ("wartet", 2, 2))
        self.assertEqual(B["kalender"]["zustand"], "wartet")
        self.assertEqual(B["projekte"]["zustand"], "wartet")          # no candidate yet, but the rules are not read: not "none"
        self.assertEqual(B["anwesenheit"]["zustand"], "aus")          # switched off in the settings: not counted
        self.assertEqual((e["erledigt"], e["gesamt"]), (0, 4))

    def test_running_and_each_reason_gives_the_right_sentence(self):
        e = einrichtung.stand(self.st, laeuft=True)
        self.assertTrue(e["laeuft"])
        self.assertEqual(e["bausteine"]["lernen"]["zustand"], "laeuft")
        self.assertIn("liest gerade", e["tun"])
        for abbruch, zustand, wort in (("nicht_angemeldet", "fehler", "/login"), ("nicht_installiert", "fehler", "Installieren"),
                                       ("limit", "wartet", "Nutzungslimit"), ("zeit", "wartet", "Zeit")):
            self.lauf(abbruch)
            e = einrichtung.stand(self.st, laeuft=False)
            self.assertEqual((e["bausteine"]["kursregeln"]["zustand"], e["grund"]), (zustand, abbruch), abbruch)
            self.assertIn(wort, e["tun"], abbruch)
            self.assertTrue(e["tun_en"])

    def test_finished_setup(self):
        self.alles_gelesen()
        e = einrichtung.stand(self.st, laeuft=False)
        self.assertTrue(e["fertig"], e)
        self.assertEqual(e["tun"], "")
        self.assertEqual(e["bausteine"]["projekte"]["gefunden"], 2)
        self.assertEqual(einrichtung.selbstcheck(self.st, {"today": TODAY.isoformat(), "courses": [], "kalender": [
            {"art": "pruefungen", "von": "2027-01-11", "bis": "2027-01-22"}]}, e), [])

    def test_status_display_writes_nothing(self):
        einrichtung.stand(self.st, laeuft=False)
        self.assertFalse(self.st.system("ki_state.json").exists())    # plan() adopts and writes – the display must not

    def test_lock_of_a_living_run_counts_as_running(self):
        from syllaai.__main__ import device_id, device_name
        self.assertFalse(einrichtung.lauf_aktiv(self.st))
        write_json(self.st.system("lock.json"), {"geraet": device_name(), "geraet_id": device_id(), "pid": os.getpid(), "was": "run",
                                                 "seit": datetime.now().isoformat(timespec="seconds")})
        self.assertTrue(einrichtung.lauf_aktiv(self.st))
        write_json(self.st.system("lock.json"), {"geraet": device_name(), "geraet_id": device_id(), "pid": 2 ** 22 + 12345, "was": "run",
                                                 "seit": datetime.now().isoformat(timespec="seconds")})
        self.assertFalse(einrichtung.lauf_aktiv(self.st))             # a crashed run does not block the display


class TestPage(Base):
    def test_page_and_lage_carry_the_state(self):
        lage = analyze.run(self.st, today=TODAY, log=lambda *a: None)
        self.assertFalse(lage["einrichtung"]["fertig"])
        html = dashboard.page(self.st)
        self.assertIn('"einrichtung": {"fertig": false', html)
        self.assertIn("suOpen('projekte')", html)                     # menu entries stay while not read
        self.assertIn("suOpen('lernen')", html)
        self.assertNotIn("11.–22.01.", html)                          # exam weeks come from the calendar, not from a fixed text
        self.assertNotIn("11–22 Jan", html)
        kontext.write(self.st)
        self.assertIn("Einrichtung nicht fertig", (self.st.root / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_refresh_says_when_a_run_is_already_working(self):
        from http.server import ThreadingHTTPServer
        import threading
        from syllaai.__main__ import device_id, device_name
        write_json(self.st.system("lock.json"), {"geraet": device_name(), "geraet_id": device_id(), "pid": os.getpid(), "was": "run",
                                                 "seit": datetime.now().isoformat(timespec="seconds")})
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.st))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        with mock.patch("syllaai.__main__.full_run") as fr:
            req = urllib.request.Request(base + "/api/aktualisieren", data=b"{}", method="POST",
                                         headers={"X-SyllaAI": "1", "Content-Type": "application/json", "Origin": base})
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(json.loads(r.read()), {"ok": True, "schon": True})
            fr.assert_not_called()
        req = urllib.request.Request(base + "/api/stand", headers={"X-SyllaAI": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertTrue(json.loads(r.read())["laeuft"])


class TestCalendar(Base):
    def test_odd_file_name_is_found_by_its_content(self):
        f = self.guide / "dateien" / "2026-09-05_BIB3 - Academic Year 1.md"
        f.rename(self.guide / "dateien" / "2026-09-05_Dates BIB3.md")
        write_md(self.guide / "dateien" / "2026-09-05_Dates BIB3.md", {"canvas_id": 1}, "Autumn holiday … Exam week 11–22 Jan … Semester 2 starts 1 Feb")
        write_md(self.guide / "dateien" / "2026-09-01_Welcome.md", {"canvas_id": 2}, "Welcome to the school.")
        cand, eigene = ki.kalender_kandidaten(self.guide.parent)
        self.assertEqual([c.name for c in cand], ["2026-09-05_Dates BIB3.md"])
        self.assertEqual(eigene, [])

    def test_no_calendar_is_said_and_an_own_file_is_read(self):
        (self.guide / "dateien" / "2026-09-05_BIB3 - Academic Year 1.md").unlink()
        self.alles_gelesen()
        (self.st.root / "2_hochschule" / "LSB" / "kalender.json").unlink()
        lage = analyze.run(self.st, today=TODAY, log=lambda *a: None)
        self.assertEqual(lage["einrichtung"]["bausteine"]["kalender"]["zustand"], "leer")
        self.assertTrue(lage["einrichtung"]["fertig"])                # nothing more to read – the gap is a self-check item
        hit = [c for c in lage["selbstcheck"] if c["art"] == "kalender"]
        self.assertEqual(len(hit), 1)
        self.assertIn("kalender_eigen", hit[0]["text"])
        ordner = self.st.root / "2_hochschule" / "LSB" / "kalender_eigen"
        self.assertTrue((ordner / "LIESMICH.txt").exists())           # the place exists, with a note – and the note is no calendar
        self.assertEqual(ki.Pipeline(self.st, log=lambda *a: None)._t_kalender(), [])
        (ordner / "calendar.pdf").write_bytes(b"%PDF-1.4 x")
        t = ki.Pipeline(self.st, log=lambda *a: None)._t_kalender()
        self.assertEqual(len(t), 1)
        self.assertIn("kalender_eigen/calendar.pdf", t[0].prompt)
        self.assertEqual(einrichtung.stand(self.st, laeuft=False)["bausteine"]["kalender"]["zustand"], "wartet")


class TestGaps(Base):
    def test_subject_with_info_in_its_name_is_a_teaching_course(self):
        for name, info in (("BIB - Student Guide", True), ("Info Desk", True), ("BIB3_Semester 1_Information Systems_A", False),
                           ("Business Informatics", False), ("Orientation Week", True), ("Microeconomics", False)):
            self.assertEqual(crawl.is_info_course({"name": name}), info, name)

    def test_project_that_is_only_in_the_syllabus_becomes_a_candidate(self):
        write_json(self.st.system("kursregeln.json"), {c: {"pruefungen": [], "gewichte_syllabus": {"Final": 60, "Team Project": 40}} for c in ("100", "200")})
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "a", "course_id": 100, "task_id": None, "titel": "x", "frist": "2026-12-01", "schritte": []}]})
        t = ki.Pipeline(self.st, log=lambda *a: None)._t_projekte()
        self.assertEqual(len(t), 1)
        payload = json.loads(t[0].fp_parts[0])
        self.assertEqual(list(payload["notenteile_laut_syllabus"]), ["200"])          # course 100 has a project already
        self.assertEqual(payload["notenteile_laut_syllabus"]["200"]["notenteile"], {"Team Project": 40})
        # every course has its project: the payload is as it always was (no new AI call for existing users)
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "a", "course_id": 100}, {"id": "b", "course_id": 200}]})
        self.assertEqual(ki.Pipeline(self.st, log=lambda *a: None)._t_projekte(), [])

    def test_self_check_names_what_is_missing(self):
        self.alles_gelesen()
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "a", "course_id": 100, "task_id": None, "titel": "x", "frist": "2026-12-01", "schritte": []}]})
        ks = {"projekte": {"fp": ki.Pipeline(self.st, log=lambda *a: None)._t_projekte()[0].fp, "ok": True},
              "kapitel:100:x": {"ok": False, "art": "ungueltig", "versuche": 3, "titel": "Lernkarten Micro · S1"}}
        write_json(self.st.system("ki_state.json"), ks)
        # Marketing: slides are pictures only
        d = self.st.course_dir("Marketing")
        write_md(d / "dateien" / "2026-09-14_Session 1.md", {"canvas_id": 2000}, "## Folie 1\n")
        shutil.rmtree(d / "lernen" / "kapitel")
        (d / "lernen" / "lernstoff.json").unlink()
        lage = analyze.run(self.st, today=TODAY, log=lambda *a: None)
        arten = {c["art"]: c for c in lage["selbstcheck"]}
        self.assertIn("projekt_fehlt", arten)
        self.assertIn("Marketing", arten["projekt_fehlt"]["text"])
        self.assertIn("lernen_kein_text", arten)
        self.assertIn("ki_fest", arten)
        self.assertEqual(arten["projekt_fehlt"]["key"], "check:projekt_fehlt:200")
        kontext.write(self.st)
        self.assertIn("Selbst-Check: Marketing", (self.st.root / "CLAUDE.md").read_text(encoding="utf-8"))
        write_json(self.st.student("erledigt.json"), {c["key"]: {"status": "verworfen"} for c in lage["selbstcheck"]})
        kontext.write(self.st)
        self.assertNotIn("Selbst-Check:", (self.st.root / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_canvas_grade_that_is_counted_nowhere(self):
        write_json(self.st.raw("100", "assignment_groups.json"), [{"name": "Exams", "group_weight": 50, "assignments": [
            {"id": 7, "name": "Midterm", "points_possible": 20, "submission": {"score": 14, "posted_at": "2026-11-01T10:00:00Z"}},
            {"id": 8, "name": "Roll Call Attendance", "points_possible": 100, "submission": {"score": 90, "posted_at": "2026-11-01T10:00:00Z"}}]}])
        self.assertEqual(einrichtung._noten_ungezaehlt(self.st, {"id": 100, "noten": {"teile": [], "luecken": []}}), ["Midterm"])
        self.assertEqual(einrichtung._noten_ungezaehlt(self.st, {"id": 100, "noten": {"teile": [{"posten": [{"id": 7}]}], "luecken": []}}), [])

    def test_file_order_is_the_same_on_mac_and_windows(self):
        d = self.st.course_dir("Micro") / "dateien"
        write_md(d / "b_lower.md", {"canvas_id": 3}, LONG)
        write_md(d / "A_upper.md", {"canvas_id": 4}, LONG)
        prompt = ki.Pipeline(self.st, log=lambda *a: None)._t_lernquellen(100, {"name": "Micro"}, self.st.course_dir("Micro"))[0].prompt
        self.assertLess(prompt.index("A_upper.md"), prompt.index("b_lower.md"))
        self.assertLess(prompt.index("2026-09-14_Session 1.md"), prompt.index("A_upper.md"))


class TestDoctor(Base):
    def cfg(self, **extra):
        return cfgmod.DeviceConfig(canvas_url="https://x", token_file="", data_dir=str(self.st.root), language="de", extra={"rolle": "haupt", **extra})

    def test_claude_missing_or_logged_out_is_a_clear_no(self):
        lines: list = []
        with mock.patch.object(ki, "find_claude", return_value=None):
            p = doctor.claude(True)
            self.assertEqual(doctor.drucken(p, True, lines.append), 1)
        self.assertTrue(any("Das ist zu tun" in l and "/login" in l for l in lines))
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), \
                mock.patch.object(ki, "call_claude", side_effect=ki.KIError("nicht_angemeldet", "x")):
            p = doctor.claude(True)
            self.assertEqual([x["ok"] for x in p], [True, False])
            self.assertEqual(doctor.drucken(p, True, lambda *_: None), 1)
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), \
                mock.patch.object(ki, "call_claude", side_effect=ki.KIError("limit", "x")):
            self.assertEqual(doctor.drucken(doctor.claude(False), False, lambda *_: None), 0)     # logged in, just busy
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), mock.patch.object(ki, "call_claude", return_value=({"ok": True}, {})):
            self.assertEqual(doctor.drucken(doctor.claude(True), True, lambda *_: None), 0)

    def test_full_check_names_the_open_blocks(self):
        self.lauf("nicht_angemeldet")
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"):
            p = doctor.pruefen(self.cfg(), self.st, call=False, canvas=False)
        offen = [x for x in p if "Noch nicht gelesen" in x["was"]]
        self.assertEqual(len(offen), 1)
        self.assertIs(offen[0]["ok"], False)
        self.assertIn("Kursregeln", offen[0]["was"])
        self.assertIn("/login", offen[0]["tun"])
        zweit = doctor.pruefen(self.cfg(rolle="zweit"), self.st, call=False, canvas=False)
        self.assertTrue(any("Zweitgerät" in x["was"] for x in zweit))

    def test_installers_check_claude_and_offer_to_check_again(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("install_mac.sh", "install_windows.ps1"):
            s = (root / name).read_text(encoding="utf-8")
            self.assertIn("doctor --claude", s, name)
            self.assertIn("check again", s, name)


if __name__ == "__main__":
    unittest.main()
