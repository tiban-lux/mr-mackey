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


class TestRunGuards(Base):
    """What protects the user's Claude plan and keeps a run from stopping for the wrong reason."""

    def pipe(self):
        return ki.Pipeline(self.st, log=lambda *a: None)

    def test_daily_ceiling_stops_before_any_call(self):
        heute = datetime.now().isoformat(timespec="seconds")
        with open(self.st.system("ki_log.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"zeit": heute, "aufgabe": "x", "ok": True, "sekunden": ki.TAG_MINUTEN * 60 + 5}) + "\n")
            f.write(json.dumps({"zeit": "2020-01-01T10:00:00", "aufgabe": "alt", "ok": True, "sekunden": 99999}) + "\n")
        self.assertEqual(ki.verbrauch_heute(self.st), ki.TAG_MINUTEN * 60 + 5)
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), mock.patch.object(ki, "call_claude") as cc:
            rep = self.pipe().run(workers=1)
        cc.assert_not_called()
        self.assertEqual(rep["abgebrochen"], "tagesgrenze")
        e = einrichtung.stand(self.st, laeuft=False)
        self.assertEqual((e["grund"], e["bausteine"]["lernen"]["zustand"]), ("tagesgrenze", "wartet"))
        self.assertIn("morgen", e["tun"])

    def test_after_a_usage_limit_the_next_runs_do_not_even_try(self):
        self.lauf("limit")
        ks = read_json(self.st.system("ki_state.json"))
        ks["_lauf"]["zeit"] = datetime.now().isoformat(timespec="seconds")
        write_json(self.st.system("ki_state.json"), ks)
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), mock.patch.object(ki, "call_claude") as cc:
            self.assertEqual(self.pipe().run(workers=1)["abgebrochen"], "limit")
            cc.assert_not_called()
            ks["_lauf"]["zeit"] = "2026-01-01T10:00:00"                       # long ago: try again
            write_json(self.st.system("ki_state.json"), ks)
            cc.side_effect = ki.KIError("limit", "x")
            self.pipe().run(workers=1)
            self.assertTrue(cc.called)

    def test_login_word_in_one_step_does_not_stop_the_run(self):
        calls = []

        def fake(prompt, schema, cwd, *a, **kw):
            calls.append(prompt[:20])
            if prompt.startswith("Antworte mit ok"):
                return {"ok": True}, {}                                          # the double check: Claude IS logged in
            raise ki.KIError("nicht_angemeldet", "page said: please log in")
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), mock.patch.object(ki, "call_claude", fake):
            rep = self.pipe().run(workers=1)
        self.assertIsNone(rep["abgebrochen"])
        self.assertEqual(len([c for c in calls if c.startswith("Antworte mit ok")]), 1)      # asked once per run
        self.assertGreater(rep["fehler"], 1)                                     # the other steps were still tried
        e = einrichtung.stand(self.st, laeuft=False)
        self.assertEqual(e["grund"], "fehler")
        self.assertIn("please log in", e["tun"])                                 # the original message, not a guess
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), \
                mock.patch.object(ki, "call_claude", side_effect=ki.KIError("nicht_angemeldet", "x")):
            self.assertEqual(self.pipe().run(workers=1)["abgebrochen"], "nicht_angemeldet")   # really logged out: stop

    def test_chrome_is_started_only_when_closed_and_wanted(self):
        with mock.patch.object(ki, "chrome_laeuft", return_value=False), mock.patch.object(ki.subprocess, "run") as r, \
                mock.patch.object(ki.sys, "platform", "darwin"):
            self.assertTrue(ki.chrome_bereit({"technik": {"chrome": True}}, lambda *a: None, warten=0))
            self.assertEqual(r.call_args[0][0], ["open", "-g", "-a", "Google Chrome"])       # in the background
            r.reset_mock()
            self.assertFalse(ki.chrome_bereit({"technik": {"chrome_selbst_oeffnen": False}}, lambda *a: None, warten=0))
            self.assertFalse(ki.chrome_bereit({"technik": {"chrome": False}}, lambda *a: None, warten=0))
            r.assert_not_called()
        with mock.patch.object(ki, "chrome_laeuft", return_value=True), mock.patch.object(ki.subprocess, "run") as r:
            self.assertFalse(ki.chrome_bereit({}, lambda *a: None, warten=0))
            r.assert_not_called()

    def test_attendance_is_tried_at_most_twice_a_day(self):
        self.alles_gelesen()
        s = read_json(self.st.system("settings.json"))
        s["technik"] = {"chrome": True, "canvas_url": "https://x.instructure.com"}
        write_json(self.st.system("settings.json"), s)
        write_json(self.st.raw("rollcall_tools.json"), {"100": 5, "200": None})
        tried = []

        def fake(prompt, schema, cwd, *a, **kw):
            if kw.get("chrome"):
                tried.append(1)
                raise ki.KIError("chrome", "not connected")
            raise ki.KIError("fehler", "x")
        with mock.patch.object(ki, "find_claude", return_value="/x/claude"), mock.patch.object(ki, "call_claude", fake), \
                mock.patch.object(ki, "chrome_bereit") as cb:
            for _ in range(4):
                ki.Pipeline(self.st, log=lambda *a: None).run(workers=1, only="anwesenheit")
        self.assertEqual(len(tried), 2)                                          # not once per hourly run
        self.assertEqual(cb.call_count, 2)                                       # Chrome is opened for the round, not after
        self.assertEqual(einrichtung.stand(self.st, laeuft=False)["bausteine"]["anwesenheit"]["grund"], "chrome")

    def test_group_assignment_is_found_by_the_canvas_mark_and_never_twice(self):
        write_json(self.st.raw("100", "assignment_groups.json"), [{"name": "Work", "assignments": [
            {"id": 9, "name": "Writers' Room promoting the school", "due_at": "2026-12-14T10:00:00Z", "submission_types": ["online_upload"],
             "group_category_id": 1783, "description": "x"},
            {"id": 10, "name": "Essay", "due_at": "2026-12-14T10:00:00Z", "submission_types": ["online_upload"], "description": "x"}]}])
        write_json(self.st.system("projekte.json"), {"projekte": [
            {"id": "c100-abc", "course_id": 100, "task_id": None, "titel": "Workshop", "frist": "2026-12-14", "schritte": []}]})
        with mock.patch.object(ki, "_today", return_value=date(2026, 12, 1)):
            t = ki.Pipeline(self.st, log=lambda *a: None)._t_projekte()[0]
            self.assertEqual([a["id"] for a in json.loads(t.fp_parts[0])["aufgaben"]], [9])
            neu = {"course_id": 100, "task_id": 9, "titel": "Writers' Room", "art": "Gruppe", "frist": "2026-12-14T10:00:00Z", "anteil": "unbekannt",
                   "thema": None, "team": [], "anforderungen": [], "unbekannt": [], "quelle": "x", "termine": [],
                   "schritte": [{"text": "a"}, {"text": "b"}]}
            t.apply({"projekte": [neu, {**neu, "course_id": 200, "task_id": None, "titel": "Other"}]})
        ps = read_json(self.st.system("projekte.json"))["projekte"]
        self.assertEqual([(p["course_id"], p["titel"]) for p in ps], [(100, "Workshop"), (200, "Other")])   # same course + day = same project


class TestAutoRun(Base):
    """The open app starts a run itself when nothing else did (Mac with the data in iCloud Drive, laptop was asleep)."""

    def cfg(self, **extra):
        return cfgmod.DeviceConfig(canvas_url="https://x", token_file="", data_dir=str(self.st.root), language="de", extra={"rolle": "haupt", **extra})

    def test_when_a_run_is_due(self):
        tag = datetime(2026, 12, 1, 10, 0)
        self.assertTrue(app.auto_faellig(self.st, self.cfg(), tag))                               # no run yet
        write_json(self.st.system("letzter_lauf.json"), {"ok": True, "ende": "2026-12-01T09:20:00"})
        self.assertFalse(app.auto_faellig(self.st, self.cfg(), tag))                              # 40 min: the hourly job works
        write_json(self.st.system("letzter_lauf.json"), {"ok": True, "ende": "2026-12-01T08:30:00"})
        self.assertTrue(app.auto_faellig(self.st, self.cfg(), tag))                               # 90 min: nobody ran
        self.assertFalse(app.auto_faellig(self.st, self.cfg(), tag, letzter_versuch=datetime(2026, 12, 1, 9, 30)))   # own try 30 min ago
        self.assertFalse(app.auto_faellig(self.st, self.cfg(), datetime(2026, 12, 1, 3, 0)))      # not at night
        self.assertFalse(app.auto_faellig(self.st, self.cfg(rolle="zweit"), tag))                 # view-only device
        self.assertFalse(app.auto_faellig(self.st, self.cfg(auto_lauf=False), tag))               # switched off
        self.assertFalse(app.auto_faellig(self.st, None, tag))
        from syllaai.__main__ import device_id, device_name
        write_json(self.st.system("lock.json"), {"geraet": device_name(), "geraet_id": device_id(), "pid": os.getpid(), "was": "run",
                                                 "seit": datetime.now().isoformat(timespec="seconds")})
        self.assertFalse(app.auto_faellig(self.st, self.cfg(), tag))                              # a run is working


if __name__ == "__main__":
    unittest.main()
