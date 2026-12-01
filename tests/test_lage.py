"""Tests for what the user is shown about exams, grades, workload, notices, ✓/✕ marks and the eval.

Every case here is a mistake Mr. Mackey really made on 28.11.2026 (found by the eval and by the user) – see CHANGELOG 0.5.0.
No Canvas, no Claude.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import analyze, config as cfgmod, eval as evalmod, ki, kontext, nachrichten, projekte, pruefung  # noqa: E402
from syllaai.storage import Store, read_json, write_json, write_md  # noqa: E402

TODAY = date(2026, 11, 28)
PAST = "2026-11-09T15:00:00Z"


def sub(state="unsubmitted", score=None, posted=None, missing=False):
    return {"workflow_state": state, "score": score, "posted_at": posted, "missing": missing}


def asg(i, name, due=None, types=("online_upload",), points=20.0, **s):
    return {"id": i, "name": name, "due_at": due, "submission_types": list(types), "points_possible": points,
            "submission": sub(**s), "html_url": f"https://x/{i}"}


class LageBase(unittest.TestCase):
    """One course (id 100) with a Canvas calendar: classes on Mon 30.11., Wed 16.12. and Thu 17.12.2026."""

    SESSIONS = ("2026-09-14T09:00:00+02:00", "2026-11-30T09:00:00+01:00", "2026-12-16T09:00:00+01:00", "2026-12-17T09:00:00+01:00")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        p = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")
        p.start()
        self.addCleanup(p.stop)
        st = self.st = Store(self.tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de", "layer2": {"university": "LSB"}})
        cdir = st.course_dir("Test Course")
        cdir.mkdir(parents=True, exist_ok=True)
        st.save_state({"courses": {"100": {"name": "Test Course", "info": False, "dir": st.rel(cdir)}}})
        write_json(st.raw("100", "events.json"), [{"title": "Class", "start_at": s, "end_at": s} for s in self.SESSIONS])
        write_json(st.root / "2_hochschule" / "LSB" / "kalender.json", {"quelle": "x", "gilt_fuer": "BiB", "zeitraeume": [
            {"art": "pruefungen", "von": "2027-01-11", "bis": "2027-01-22", "name": "Finals"}]})
        self.groups([])
        self.rules([])

    def groups(self, g):
        write_json(self.st.raw("100", "assignment_groups.json"), g)

    def rules(self, exams):
        write_json(self.st.system("kursregeln.json"), {"100": {"pruefungen": exams}})

    def done(self, d):
        write_json(self.st.student("erledigt.json"), d)

    def lage(self):
        return analyze.run(self.st, today=TODAY, log=lambda *a: None)

    def course_exam(self, lage, art):
        return [e for e in lage["courses"][0]["exams"] if e["art"] == art]


class TestExamKind(unittest.TestCase):
    def test_names(self):
        k = pruefung.kind
        self.assertEqual(k("Mid-Term"), ("midterm", None))
        self.assertEqual(k("Mid-term SP"), ("midterm", None))
        self.assertEqual(k("Midterm 1"), ("midterm", "1"))
        self.assertEqual(k("Exam #2"), ("exam", "2"))
        self.assertEqual(k("Final"), ("final", None))
        self.assertEqual(k("Final Written Exam"), ("final", None))
        self.assertEqual(k("Group Project - Final Presentation")[0], None)      # not an exam
        self.assertEqual(k("Personal Brochure - part 3")[0], None)


class TestWrittenExams(LageBase):
    """An exam the syllabus has no date for, but Canvas shows as graded / past, is over – not "ca. January"."""

    def test_graded_midterm_is_not_upcoming_and_counts_for_the_grade(self):
        self.rules([{"art": "Mid-Term", "datum": None, "format": "case study"}, {"art": "Final", "datum": None, "format": "written"}])
        self.groups([{"name": "Attendance", "group_weight": 0, "assignments": [
                        asg(1, "Mid-term SP", PAST, ("external_tool",), 0.0, state="graded", score=14.75, posted="2026-11-09T16:00:00Z"),
                        asg(2, "Roll Call Attendance", None, ("external_tool",), 20.0, state="graded")]},
                     {"name": "Mid-term assessment", "group_weight": 20, "assignments": []},
                     {"name": "Final Exam", "group_weight": 50, "assignments": []}])
        lage = self.lage()
        self.assertEqual([e["art"] for e in lage["exams"]], ["Final"])                     # the mid-term is gone from "upcoming"
        mid = self.course_exam(lage, "Mid-Term")[0]
        self.assertTrue(mid["geschrieben"])
        self.assertEqual(mid["datum"], "2026-11-09")
        self.assertEqual(mid["note"], "14.75 / 20")
        c = lage["courses"][0]
        self.assertEqual(c["grade20"], 14.8)                                               # 0 possible points -> LSB scale 0–20
        self.assertEqual(c["grade_parts"][0]["group"], "Mid-term assessment")              # counted with the weight it belongs to

    def test_numbered_exam_matches_its_group_only(self):
        self.rules([{"art": "Exam #1", "datum": None, "format": "MC"}, {"art": "Exam #2", "datum": None, "format": "MC"}])
        self.groups([{"name": "Exam #1", "group_weight": 20, "assignments": [
                        asg(9, "Organisational Behaviour - Mid-term", "2026-11-16T09:00:00Z", ("external_tool",), state="graded")]},
                     {"name": "Exam #2", "group_weight": 20, "assignments": []}])
        lage = self.lage()
        self.assertTrue(self.course_exam(lage, "Exam #1")[0]["geschrieben"])
        self.assertEqual(self.course_exam(lage, "Exam #1")[0]["datum"], "2026-11-16")
        self.assertEqual([e["art"] for e in lage["exams"]], ["Exam #2"])
        self.assertTrue(lage["exams"][0]["ungefaehr"])
        self.assertIsNone(lage["courses"][0]["grade20"])                                   # graded but not released: no grade shown

    def test_midterm_without_date_is_never_moved_into_the_final_exam_weeks(self):
        self.rules([{"art": "Mid-Term", "datum": None, "format": None}])
        self.assertEqual(self.lage()["exams"], [])

    def test_fixed_future_date_is_not_overruled(self):
        self.rules([{"art": "Midterm", "datum": "2026-12-16", "format": None}])
        self.groups([{"name": "Midterm", "group_weight": 30, "assignments": [
            asg(3, "Midterm practice quiz", PAST, state="graded", score=12, posted=PAST)]}])
        lage = self.lage()
        self.assertEqual([e["datum"] for e in lage["exams"]], ["2026-12-16"])
        self.assertNotIn("geschrieben", lage["exams"][0])

    def test_completion_marks_are_not_grades(self):
        self.groups([{"name": "Participation", "group_weight": 20, "assignments": [
            asg(4, "Chapter 4", PAST, points=0.0, state="graded", score=0.0, posted=PAST),
            asg(5, "Chapter 5", PAST, points=0.0, state="graded", score=1.0, posted=PAST)]}])
        self.assertIsNone(self.lage()["courses"][0]["grade20"])


class TestExamMarks(LageBase):
    """✓/✕ on an exam removes it everywhere; two exams with the same name have their own key."""

    def setUp(self):
        super().setUp()
        self.rules([{"art": "Midterm", "datum": "2026-11-30", "format": "session 1"},
                    {"art": "Midterm", "datum": "2026-12-16", "format": "session 2"}])

    def test_twins_have_own_keys(self):
        self.assertEqual([e["key"] for e in self.lage()["exams"]], ["exam:100:Midterm:2026-11-30", "exam:100:Midterm:2026-12-16"])

    def test_dropping_one_session_keeps_the_other(self):
        self.done({"exam:100:Midterm:2026-11-30": {"status": "verworfen", "text": "gilt nicht für meine Gruppe"}})
        lage = self.lage()
        self.assertEqual([e["datum"] for e in lage["exams"]], ["2026-12-16"])
        self.assertEqual(sum(w["exams"] for w in lage["load"]), 1)                         # the chart counts one exam, not two
        self.assertEqual(self.course_exam(lage, "Midterm")[0]["status"], "verworfen")      # still visible (greyed) on the course page

    def test_old_key_without_date_still_counts(self):
        self.done({"exam:100:Midterm": {"status": "erledigt"}})
        self.assertEqual(self.lage()["exams"], [])

    def test_hand_in_on_exam_day_counts_once(self):
        self.groups([{"name": "Midterm Exam", "group_weight": 27, "assignments": [asg(7, "Writers' Room", "2026-12-16T13:00:00Z")]},
                     {"name": "Assignments", "group_weight": 20, "assignments": [asg(8, "Essay", "2026-12-17T13:00:00Z")]}])
        lage = self.lage()
        t = {x["id"]: x for x in lage["tasks"]}
        self.assertEqual(t[7].get("exam_key"), "exam:100:Midterm:2026-12-16")
        self.assertNotIn("exam_key", t[8])
        week = next(w for w in lage["load"] if w["week_start"] == "2026-12-14")
        self.assertEqual((week["tasks"], week["exams"]), (1, 1))                          # Essay + the exam; the hand-in is the exam

    def test_done_task_leaves_the_workload(self):
        self.groups([{"name": "Assignments", "group_weight": 20, "assignments": [asg(8, "Essay", "2026-12-17T13:00:00Z")]}])
        self.done({"task:8": {"status": "erledigt"}})
        self.assertEqual(sum(w["tasks"] for w in self.lage()["load"]), 0)


class TestUndatedAndNotes(LageBase):
    def test_graded_hand_in_without_date_is_listed(self):
        self.groups([{"name": "Self Reflection", "group_weight": 20, "assignments": [
                        asg(16, "Self Reflection", None, ("online_upload",), 20.0),
                        asg(17, "Class Participation", None, ("none",), 10.0),                       # nothing to hand in
                        asg(18, "Midterm: Mitigating circumstances", None, ("online_upload",), 20.0),  # only for special cases
                        asg(19, "Essay", "2026-12-17T13:00:00Z")]}])
        tasks = self.lage()["tasks"]
        self.assertEqual([t["id"] for t in tasks], [19, 16])                               # dated first, then "no date"
        self.assertTrue(tasks[1]["undated"])
        self.assertIsNone(tasks[1]["due"])
        kontext.write(self.st)
        self.assertIn("Ohne Frist in Canvas", (self.st.root / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_midterm_format_note_is_not_shown_under_the_final(self):
        self.rules([{"art": "Midterm", "datum": "2026-12-16", "format": None}, {"art": "Final", "datum": None, "format": None}])
        write_json(self.st.system("hinweise.json"), {"liste": [
            {"art": "pruefungsformat", "course_id": 100, "datum": None, "text": "Midterm: eigenen Laptop mitbringen", "quelle": "a", "erkannt": "2026-11-06T10:00:00"},
            {"art": "pruefungsformat", "course_id": 100, "datum": None, "text": "Alle Prüfungen: Taschenrechner erlaubt", "quelle": "b", "erkannt": "2026-11-06T10:00:00"}]})
        lage = self.lage()
        notes = {e["art"]: e.get("format_hinweise", []) for e in lage["exams"]}
        self.assertEqual(len(notes["Midterm"]), 2)
        self.assertEqual(notes["Final"], ["Alle Prüfungen: Taschenrechner erlaubt"])
        self.assertEqual(len(self.course_exam(lage, "Midterm")[0]["format_hinweise"]), 2)   # visible on the course page too


class TestSpread(LageBase):
    def test_exams_without_date_are_spread_over_the_exam_period(self):
        self.rules([{"art": "Final", "datum": None, "format": None}, {"art": "Exam #2", "datum": None, "format": None}])
        ex = self.lage()["exams"]
        self.assertEqual({e["datum"] for e in ex}, {"2027-01-11"})                         # shown: "ca." first day of the period
        self.assertEqual(len({e["verteilt"] for e in ex}), 2)                              # workload: not all on one day
        self.assertTrue(all("2027-01-11" <= e["verteilt"] <= "2027-01-22" for e in ex))


class TestClassDates(LageBase):
    """A date for something in class on a day without class in the Canvas calendar is shown as a contradiction."""

    def action(self, text):
        self.groups([{"name": "Team project", "group_weight": 30, "assignments": [asg(9, "Team Project", "2026-12-13T22:59:59Z")]}])
        write_json(self.st.system("handlungen.json"), {"9": {"de": text, "en": text}})
        return [w for w in self.lage()["warnings"] if w.get("art") == "widerspruch"]

    def test_presentation_on_a_day_without_class(self):
        w = self.action("Arbeit bis 13.12.2026 in Canvas hochladen + am 15.12.2026 in der Klasse präsentieren (5 Min. pro Person)")
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["datum"], "2026-12-15")
        self.assertIn("16.12., 17.12.", w[0]["title"])
        self.assertNotIn("13.12.", w[0]["title"])                                          # the upload deadline is not a class date

    def test_class_day_is_fine(self):
        self.assertEqual(self.action("Bis 13.12.2026 hochladen + am 16.12.2026 in der Klasse präsentieren"), [])

    def test_outside_the_teaching_weeks_is_fine(self):
        self.assertEqual(self.action("Bis 13.12.2026 hochladen + am 18.01.2027 in der Klasse präsentieren"), [])

    def test_project_date_and_same_day_only_once(self):
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "p", "course_id": 100, "titel": "Team Project",
            "termine": [{"datum": "2026-12-15", "was": "Präsentation im Kurs"}],
            "schritte": [{"id": "s1", "text": "Präsentieren im Kurs", "frist": "2026-12-15T09:00:00+01:00"}]}]})
        self.assertEqual(len(self.action("Am 15.12.2026 in der Klasse präsentieren")), 1)


class TestErasmus(unittest.TestCase):
    def ann(self, i, titel, datum, **kw):
        return {"id": i, "titel": titel, "datum": datum, "aktuell": True, "erasmus": True, "fach": "wichtig", "link": "l", **kw}

    def test_event_date(self):
        self.assertEqual(analyze.event_date("CEO Talks – COO of PayPal Europe – 26 November", "2026-11-20"), date(2026, 11, 26))
        self.assertEqual(analyze.event_date("Ice Skating Evening (24/11)", "2026-11-16"), date(2026, 11, 24))
        self.assertEqual(analyze.event_date("Info Sessions – 3 December at the Rotunda", "2026-11-20"), date(2026, 12, 3))
        self.assertEqual(analyze.event_date("Town hall 12 January", "2026-12-20"), date(2027, 1, 12))
        self.assertEqual(analyze.event_date("Top 10 tips for finals – 26 November", "2026-11-20"), date(2026, 11, 26))
        self.assertIsNone(analyze.event_date("Social Impact Project - Follow up", "2026-11-02"))
        self.assertIsNone(analyze.event_date("Handbook version 1.5 published", "2026-11-02"))          # not a date

    def test_past_event_and_repeated_reminders(self):
        anns = [self.ann(1, "REMINDER: CEO Talks – 26 November", "2026-11-20"), self.ann(2, "REMINDER: CEO Talks – 26 November", "2026-11-25"),
                self.ann(3, "Career Fair – 3 December", "2026-11-21"), self.ann(4, "REMINDER: Career Fair – 3 December", "2026-11-27")]
        got = analyze.erasmus_items(anns, date(2026, 11, 28))
        self.assertEqual([a["id"] for a in got], [4])                                      # CEO talk is over; one line per event
        self.assertEqual(got[0]["event"], "2026-12-03")


class TestNotices(LageBase):
    def test_same_news_from_two_sources_is_one_notice(self):
        a = {"art": "ausfall", "course_id": None, "datum": "2026-11-23", "text": "TA-Sitzung Microeconomics heute (23.11.) fällt aus.", "quelle": "mail"}
        b = {"art": "ausfall", "course_id": 1197, "datum": "2026-11-23", "text": "Microeconomics: Die TA-Sitzung vom 23.11. ist ausgefallen.", "quelle": "canvas"}
        c = {"art": "aufgabe", "course_id": 1200, "datum": "2026-12-07", "text": "Team-Meeting am 7.12., Material mitbringen", "quelle": "canvas"}
        d = {"art": "termin_aenderung", "course_id": 1200, "datum": "2026-12-07", "text": "Sitzung vom 8.12. auf den 7.12. vorverlegt", "quelle": "canvas"}
        self.assertTrue(ki.same_notice(a, b))
        self.assertFalse(ki.same_notice(c, d))
        self.assertFalse(ki.same_notice(a, c))

    def test_mails_that_are_never_stored(self):
        write_json(self.st.system("announcements.json"), [{"id": 6777, "titel": "Cancelled TA session (23/11)", "aktuell": True, "fach": "wichtig"}])
        skip = lambda **m: nachrichten.skip_mail(self.st, {"kategorie": "sonstiges", "von": "x", "betreff": "", "vorschau": "", **m})  # noqa: E731
        self.assertEqual(skip(betreff="Dein ChatGPT Code lautet 123456", von="ChatGPT"), "konto")
        self.assertEqual(skip(betreff="New sign-in to your OpenAI account"), "konto")
        self.assertEqual(skip(betreff="Schedule", vorschau="Dear BiB3 … View announcement | Update your notification settings", kategorie="prof"),
                         "canvas_benachrichtigung")
        self.assertEqual(skip(betreff="Cancelled TA session (23/11)", kategorie="prof"), "canvas_benachrichtigung")   # Canvas has it in full
        self.assertIsNone(skip(betreff="Sign in to AI Labs", von="DoNotReply"))                                       # lab access: keep
        self.assertIsNone(skip(betreff="Room change for tomorrow", vorschau="We meet in Classroom B.", kategorie="prof"))

    def test_event_announcement_of_the_info_course_reaches_the_ai(self):
        guide = self.st.root / "2_hochschule" / "LSB" / "student_guide" / "ankuendigungen"
        write_md(guide / "2026-11-25_CEO Talk.md", {"schicht": 2, "canvas_id": 6789}, "# CEO Talk\nTime: 18:00 · Classroom A")
        write_md(guide / "2026-11-27_Hult Prize.md", {"schicht": 2, "canvas_id": 6794}, "# Prize\nwin money")
        write_json(self.st.system("announcements.json"), [{"id": 6789, "aktuell": True, "fach": "wichtig", "titel": "CEO"},
                                                          {"id": 6794, "aktuell": True, "fach": "muell", "titel": "Prize"}])
        names = [f.name for f in nachrichten.recent_files(self.st, None)]
        self.assertIn("2026-11-25_CEO Talk.md", names)
        self.assertNotIn("2026-11-27_Hult Prize.md", names)                                # filtered out stays out (no AI cost)
        future = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
        self.assertEqual(nachrichten.recent_files(self.st, future), [])                    # nothing new since then


class TestProjects(LageBase):
    def setUp(self):
        super().setUp()
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "p", "course_id": 100, "titel": "Team Project", "frist": "2026-12-13",
            "team": [], "unbekannt": ["Team", "Welcher Termin gilt"], "schritte": [{"id": "s1", "text": "Schreiben"}]}]})
        write_json(self.st.raw("groups.json"), [{"course_id": 100, "name": "Team 1", "mitglieder": ["A", "B"]}])

    def test_team_from_canvas_group_and_ticked_question(self):
        p = projekte.laden(self.st)["projekte"][0]
        self.assertEqual(p["team"], ["A", "B"])
        self.assertEqual(p["unbekannt"], ["Welcher Termin gilt"])                          # the team is known -> not a question
        self.assertEqual(projekte.offene_fragen(p, {}), ["Welcher Termin gilt"])
        self.assertEqual(projekte.offene_fragen(p, {"frage:p:Welcher Termin gilt": {"status": "erledigt"}}), [])

    def test_context_page_lists_only_open_questions_and_knows_written_exams(self):
        self.rules([{"art": "Mid-Term", "datum": None, "format": None}])
        self.groups([{"name": "Mid-term assessment", "group_weight": 20, "assignments": [
            asg(1, "Mid-term", PAST, state="graded", score=14.75, posted=PAST)]}])
        self.lage()
        kontext.write(self.st)
        text = (self.st.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Test Course: Mid-Term – Note 14.75 / 20", text)
        self.assertIn("Team Project: Welcher Termin gilt", text)
        self.assertNotIn("Team Project: Team", text)
        self.done({"frage:p:Welcher Termin gilt": {"status": "erledigt", "text": "14.12."}})
        kontext.write(self.st)
        self.assertNotIn("Welcher Termin gilt", (self.st.root / "CLAUDE.md").read_text(encoding="utf-8"))


class TestStaleWindow(LageBase):
    """A dashboard window opened before a mark was set elsewhere must not overwrite that mark (23.11.: a note
    "sent by mail" was replaced by a bare ✕ an hour later)."""

    def setUp(self):
        super().setUp()
        from http.server import ThreadingHTTPServer
        from syllaai import app
        write_json(self.st.system("lage.json"), {"courses": [], "tasks": [], "exams": [], "warnings": [], "load": []})
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.st))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def post(self, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_address[1]}/api/status", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-SyllaAI": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def get(self, route):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_address[1]}{route}", headers={"X-SyllaAI": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_stale_click_does_not_replace_a_newer_mark(self):
        self.done({"task:9": {"status": "erledigt", "zeit": "2026-11-23T12:52:00", "text": "per Mail an die Dozentin gesendet"}})
        r = self.post({"key": "task:9", "status": "verworfen", "text": "SP · Write a text", "war": None})   # the page thought: still open
        self.assertTrue(r["konflikt"])
        self.assertEqual(r["aktuell"]["text"], "per Mail an die Dozentin gesendet")
        self.assertEqual(read_json(self.st.student("erledigt.json"))["task:9"]["status"], "erledigt")

    def test_normal_clicks_still_work(self):
        self.assertTrue(self.post({"key": "task:9", "status": "erledigt", "text": "x", "war": None})["ok"])
        self.assertTrue(self.post({"key": "task:9", "status": None, "war": "erledigt"})["ok"])               # undo
        self.assertNotIn("task:9", read_json(self.st.student("erledigt.json")))
        self.assertTrue(self.post({"key": "task:9", "status": "verworfen", "text": "x"})["ok"])              # old page without "war"

    def test_page_learns_about_marks_made_elsewhere(self):
        before = self.get("/api/stand")["status"]
        self.done({"task:9": {"status": "erledigt"}})
        import os
        os.utime(self.st.student("erledigt.json"), (before + 5, before + 5))
        self.assertNotEqual(self.get("/api/stand")["status"], before)


class TestEval(LageBase):
    def setUp(self):
        super().setUp()
        self.rules([{"art": "Mid-Term", "datum": None, "format": None}, {"art": "Final", "datum": None, "format": None},
                    {"art": "Midterm", "datum": "2026-11-30", "format": "s1"}, {"art": "Midterm", "datum": "2026-12-16", "format": "s2"}])
        self.groups([{"name": "Mid-term assessment", "group_weight": 20, "assignments": [
                        asg(1, "Mid-term", PAST, points=0.0, state="graded", score=14.75, posted=PAST)]},
                     {"name": "Assignments", "group_weight": 20, "assignments": [
                        asg(8, "Essay", "2026-12-17T13:00:00Z"), asg(9, "Brochure", "2026-11-23T17:00:00Z", missing=True)]}])
        self.done({"task:9": {"status": "erledigt", "text": "per Mail gesendet"}})
        self.lage()
        self.cases = [
            {"nr": 1, "typ": "frist", "task_id": 8, "datum": "2026-12-17", "zeit": "14:00", "status": "offen", "frage": "Essay?", "antwort": "17.12. 14:00"},
            {"nr": 2, "typ": "frist", "task_id": 9, "status": "nicht_offen", "frage": "Brochure?", "antwort": "per Mail abgegeben"},
            {"nr": 3, "typ": "pruefung", "kurs": "Test Course", "art": "Mid-Term", "status": "geschrieben", "datum": "2026-11-09", "note": "14,75",
             "frage": "Mid-Term?", "antwort": "geschrieben, 14,75"},
            {"nr": 4, "typ": "pruefung", "kurs": "Test Course", "art": "Final", "datum": None, "frage": "Final?", "antwort": "kein Datum"},
            {"nr": 5, "typ": "note", "kurs": "Test Course", "note": 14.75, "frage": "Note?", "antwort": "14,75"},
            {"nr": 6, "typ": "pruefung", "kurs": "Test Course", "art": "Midterm", "datum": "2026-12-16", "frage": "Midterm?", "antwort": "nur 16.12."}]
        write_json(self.st.system(evalmod.DATEI), {"faelle": self.cases})

    def test_hit_rate_and_error_list(self):
        rep = evalmod.run(self.st.root)
        self.assertEqual((rep["gesamt"], rep["richtig"]), (6, 5))
        wrong = [e for e in rep["ergebnisse"] if not e["ok"]]
        self.assertEqual([e["nr"] for e in wrong], [6])                                    # both sessions shown, only one is right
        text = evalmod.bericht(rep)
        self.assertIn("Trefferquote: 83 %", text)
        self.assertIn("Fall 6", text)

    def test_all_right_after_the_user_drops_the_wrong_session(self):
        self.done({"task:9": {"status": "erledigt"}, "exam:100:Midterm:2026-11-30": {"status": "verworfen"}})
        self.lage()
        rep = evalmod.run(self.st.root)
        self.assertEqual(rep["quote"], 100)
        self.assertIn("Keine Fehler", evalmod.bericht(rep))

    def test_exam_is_found_when_the_rules_step_renames_it(self):
        """1 Dec 2026: the rules were read again, "Mid-Term" became "Mid-Term Assessment" – the confirmed case failed."""
        self.assertTrue(evalmod._gleiche_art("Mid-Term Assessment", "Mid-Term"))
        self.assertTrue(evalmod._gleiche_art("Final Exam", "Final"))
        self.assertFalse(evalmod._gleiche_art("Exam #1", "Exam #2"))
        self.assertFalse(evalmod._gleiche_art("Midterm", "Midterm exam – session 2"))
        self.assertFalse(evalmod._gleiche_art("Mid-Term", "Final"))
        self.assertFalse(evalmod._gleiche_art("Quiz 1", "Quiz 2"))

    def test_missing_case_file_is_a_clear_message(self):
        self.st.system(evalmod.DATEI).unlink()
        with self.assertRaises(FileNotFoundError):
            evalmod.run(self.st.root)

    def test_command(self):
        from syllaai import __main__ as m
        cfg = cfgmod.DeviceConfig(canvas_url="https://x", token_file="", data_dir=str(self.st.root))
        with mock.patch.object(cfgmod, "load", lambda: cfg), mock.patch("builtins.print") as out:
            self.assertEqual(m.main(["eval"]), 1)                                          # exit code 1 while cases fail
        self.assertIn("Trefferquote", "\n".join(str(c.args[0]) for c in out.call_args_list if c.args))


class TestFirstRun(unittest.TestCase):
    """What went wrong on a second-year account (29.11.2026): last year's courses were read, and only one course had
    study material after the first run."""

    def test_only_courses_of_this_academic_year(self):
        from syllaai import crawl
        year = "2026-08-01"
        self.assertTrue(crawl.is_current({}, [{"title": "Class"}], [], year))                              # classes in the calendar
        due = [{"assignments": [{"due_at": "2026-12-11T09:00:00Z", "submission": {}}]}]
        self.assertTrue(crawl.is_current({}, [], due, year))                                               # a hand-in this year
        self.assertTrue(crawl.is_current({"created_at": "2026-09-01T08:00:00Z"}, [], [], year))            # brand new course
        old = [{"assignments": [{"due_at": "2026-01-15T09:00:00Z", "submission": {"graded_at": "2026-02-01T10:00:00Z"}},
                                {"due_at": None, "submission": {}}]}]
        self.assertFalse(crawl.is_current({"created_at": "2025-09-01T08:00:00Z"}, [], old, year))          # last year's course
        self.assertFalse(crawl.is_current({}, {"_status": 403}, {"_status": 403}, year))

    def test_courses_take_turns_inside_one_priority(self):
        T = lambda key, prio: ki.Task(key, key, prio, [key], "", {}, lambda o: None)                       # noqa: E731
        tasks = [T("kapitel:1:a", 5), T("kapitel:1:b", 5), T("kapitel:1:c", 5), T("kursregeln:1", 1),
                 T("kapitel:2:a", 5), T("kapitel:2:b", 5), T("kursregeln:2", 1), T("kapitel:3:a", 5), T("kalender", 0)]
        self.assertEqual([t.key for t in ki.fair_order(tasks)],
                         ["kalender", "kursregeln:1", "kursregeln:2",
                          "kapitel:1:a", "kapitel:2:a", "kapitel:3:a", "kapitel:1:b", "kapitel:2:b", "kapitel:1:c"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
