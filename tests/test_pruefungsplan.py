"""Tests for the school's exam schedule as its own source (schedule > Canvas calendar > syllabus).

Found 07.12.2026: the schedule had been in the data folder for days, but exams still came from the syllabus with guessed
dates and with times one hour early. All names and files here are made up. No Canvas, no Claude.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import analyze, config as cfgmod, eval as evalmod, ki, kontext, projekte, pruefung, pruefungsplan as pp  # noqa: E402
from syllaai.storage import Store, read_json, write_json, write_md  # noqa: E402

TODAY = date(2026, 12, 7)

KOPF = '---\nschicht: 3\ncanvas_id: {id}\ndatei: "Bachelor in Sample Studies - January 2027 Exam Schedule.{typ}"\ntyp: "{typ}"\n' \
       'geaendert: "{geaendert}"\n---\n# Bachelor in Sample Studies - January 2027 Exam Schedule.{typ}\n\n'

# one line per entry, as a Word file is extracted
DOCX = """Bachelor in Sample Studies

January 2027 Exams and Final Assessments

WIN3

11th January\t\t23:00\t\tOrganisation and Leadership Behaviour – Self Reflection (online submission)

12th January\t\t14:00 \t\tNegotiation / Conflict Solving (Team Presentations)

13th January\t\t\tNo Exam on this Date

14th January\t\t09:30 \t\tData – Excel Skills for Business (Team Presentations)

15th January\t\t14:30\t\tStatistics (Exam)

20th January\t\t10:00 – 12:00\tPublic Speaking (Exam)

WIN2

11th January\t\t14:30 \t\tAccounting (Retake Exam)

15th January\t\t09:00 \t\tStatistics for Finance (Exam)

Exam Guidelines for students:

Students must arrive 15 minutes before the scheduled examination start time.
"""

# one piece per line, as a PDF is extracted
PDF = """## Seite 1

Bachelor in Sample Studies

January 2027 Exams and Final Assessments

WIN3
11th January

23:00

Organisation and Leadership Behaviour – Self Reflection (online submission)
12th January

14:00

Negotiation / Conflict Solving (Team Presentations)
13th January


No Exam on this Date
14th January

09:30

Data – Excel Skills for Business (Team Presentations)
15th January

14:30

Statistics (Exam)
20th January

10:00 – 12:00

Public Speaking (Exam)
WIN2
11th January

14:30

Accounting (Retake Exam)
## Seite 2

15th January

09:00

Statistics for Finance (Exam)
Exam Guidelines for students:
"""

KURSE = {101: "Organization and Leadership Behavior", 102: "Negotiation / Conflict solving", 103: "Data Skills for Business",
         104: "Statistics", 105: "Public Speaking"}


class Lesen(unittest.TestCase):
    def test_both_layouts_give_the_same_entries(self):
        a = pp.lies_text(KOPF.format(id=1, typ="docx", geaendert="2026-12-04T08:00:00Z") + DOCX, "2026-12-01_x_1.md")
        b = pp.lies_text(KOPF.format(id=2, typ="pdf", geaendert="2026-12-04T10:00:00Z") + PDF, "2026-12-01_x_2.md")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 8)
        self.assertEqual(a[0], {"jahrgang": "WIN3", "datum": "2027-01-11", "zeit": "23:00", "bis": None,
                                "text": "Organisation and Leadership Behaviour – Self Reflection (online submission)"})
        self.assertEqual((a[5]["zeit"], a[5]["bis"], a[5]["text"]), ("10:00", "12:00", "Public Speaking (Exam)"))
        self.assertEqual((a[2]["zeit"], a[2]["text"]), (None, "No Exam on this Date"))
        self.assertEqual([e["jahrgang"] for e in a[6:]], ["WIN2", "WIN2"])

    def test_year_comes_from_the_heading_or_the_upload_date(self):
        self.assertEqual(pp.lies_text("June 2027 Exams\n\n3rd June  09:00  Statistics (Exam)\n4 June  10:00  Law (Exam)")[0]["datum"], "2027-06-03")
        # no year anywhere: the first such day after the upload
        got = pp.lies_text('---\ngeaendert: "2026-12-04T08:00:00Z"\n---\nExams\n\n15.01. 14:30 Statistics (Exam)\nJanuary 20, 10:00 Law (Exam)')
        self.assertEqual([e["datum"] for e in got], ["2027-01-15", "2027-01-20"])
        self.assertEqual(pp.lies_text("Exams\n\n15th January 14:30 Statistics (Exam)"), [])      # nothing tells the year: no guess

    def test_kinds(self):
        self.assertEqual([pp.art_von(t) for t in ("Statistics (Exam)", "X (Team Presentations)", "X – Self Reflection (online submission)",
                                                  "No Exam on this Date", "Statistics (Written Exam)", "Open Day")],
                         ["pruefung", "praesentation", "abgabe", "kein_termin", "pruefung", "unbekannt"])

    def test_course_names_match_across_spellings(self):
        self.assertEqual(pp.zuordnen("Organisation and Leadership Behaviour – Self Reflection", KURSE), (101, "self reflection"))
        self.assertEqual(pp.zuordnen("Data – Excel Skills for Business", KURSE), (103, "excel"))
        self.assertEqual(pp.zuordnen("Negotiation / Conflict Solving", KURSE)[0], 102)
        self.assertEqual(pp.zuordnen("Statistics", KURSE)[0], 104)

    def test_an_entry_that_fits_no_course_or_two_is_left_open(self):
        self.assertIsNone(pp.zuordnen("Marketing", KURSE)[0])
        self.assertIsNone(pp.zuordnen("Business", {1: "Business Law", 2: "Business Ethics"})[0])
        self.assertIsNone(pp.zuordnen("Statistics", {1: "Statistics", 2: "Statistics"})[0])

    def test_year_group_is_derived(self):
        self.assertEqual(pp.eigener_jahrgang({"layer2": {"programme": "WiN", "year": 3}}, []), ["win3"])
        self.assertEqual(pp.eigener_jahrgang({}, ["WIN3_Semester1_Statistics_A B", "WIN3_Semester1_Law_C D", "Student Guide"]), ["win3"])
        self.assertEqual(pp.eigener_jahrgang({}, ["Statistics", "Law"]), [])


class PlanBase(unittest.TestCase):
    """Five courses of year group WIN3. Classes until 16.12.; the school entered the January dates into the Canvas
    calendar (stored in UTC: 13:30Z is 14:30 local)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        p = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")
        p.start()
        self.addCleanup(p.stop)
        st = self.st = Store(self.tmp / "Daten")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de", "layer2": {"university": "Uni", "programme": "WiN", "year": 3}})
        state = {}
        for cid, name in KURSE.items():
            d = st.course_dir(name)
            d.mkdir(parents=True, exist_ok=True)
            state[str(cid)] = {"name": name, "info": False, "dir": st.rel(d)}
            write_json(st.raw(str(cid), "course.json"), {"name": f"WIN3_Semester1_{name}_A B"})
            write_json(st.raw(str(cid), "assignment_groups.json"), [])
            self.events(cid, [])
        st.save_state({"courses": state})
        self.ud = st.uni_dir("Uni")
        write_json(self.ud / "kalender.json", {"quelle": "x", "gilt_fuer": "WIN3", "zeitraeume": [
            {"art": "pruefungen", "von": "2027-01-11", "bis": "2027-01-22", "name": "Finals"}]})
        self.rules = {}
        write_json(st.system("kursregeln.json"), self.rules)

    def events(self, cid, extra):
        cls = [{"title": "WIN3_Class", "start_at": f"{d}T08:00:00Z", "end_at": f"{d}T10:00:00Z"}
               for d in ("2026-09-14", "2026-10-05", "2026-11-30", "2026-12-16")]
        write_json(self.st.raw(str(cid), "events.json"), cls + extra)

    def rule(self, cid, exams, **more):
        self.rules[str(cid)] = {"pruefungen": exams, **more}
        write_json(self.st.system("kursregeln.json"), self.rules)

    def plan(self, body=DOCX, name="2026-12-01_Bachelor in Sample Studies - January 2027 Exam Schedule_1.md", typ="docx",
             geaendert="2026-12-04T08:00:00Z"):
        f = self.ud / "student_guide" / "dateien" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(KOPF.format(id=1, typ=typ, geaendert=geaendert) + body, encoding="utf-8")
        return f

    def run_(self):
        return analyze.run(self.st, today=TODAY, log=lambda *_: None)

    @staticmethod
    def exam(lage, cid):
        return [e for e in lage["exams"] if e["course_id"] == cid]

    @staticmethod
    def notes(lage):
        return [w["title"] for w in lage["warnings"] if w.get("art") == "widerspruch"]


class Rangfolge(PlanBase):
    def test_schedule_beats_calendar_beats_syllabus(self):
        self.plan()
        self.rule(104, [{"art": "Final", "datum": "2027-01-18", "zeit": "09:00", "format": "Written"}])
        self.events(104, [{"title": "Statistics - Final Exam", "start_at": "2027-01-15T08:00:00Z", "end_at": "2027-01-15T10:00:00Z"}])
        lage = self.run_()
        e, = self.exam(lage, 104)
        self.assertEqual((e["datum"], e["zeit"], e["quelle"]), ("2027-01-15", "14:30", "pruefungsplan"))
        self.assertNotIn("ungefaehr", e)
        n = self.notes(lage)
        self.assertTrue(any("laut Prüfungsplan am 15.01. 14:30" in x and "laut Syllabus am 18.01." in x for x in n), n)
        self.assertTrue(any("laut Canvas-Kalender am 15.01. 09:00" in x and "bitte klären" in x for x in n), n)

    def test_same_start_in_schedule_and_calendar_is_no_contradiction(self):
        self.plan()
        self.rule(104, [{"art": "Final", "datum": None, "zeit": None, "format": "Written"}])
        self.events(104, [{"title": "Statistics - Final Exam", "start_at": "2027-01-15T13:30:00Z", "end_at": "2027-01-15T15:30:00Z"}])
        lage = self.run_()
        e, = self.exam(lage, 104)
        self.assertEqual((e["datum"], e["zeit"]), ("2027-01-15", "14:30–16:30"))      # the calendar adds the end
        self.assertEqual(self.notes(lage), [])

    def test_calendar_beats_syllabus_when_there_is_no_schedule(self):
        self.rule(104, [{"art": "Final", "datum": "2027-01-18", "zeit": "09:00", "format": "Written"}])
        self.events(104, [{"title": "Statistics - Final Exam", "start_at": "2027-01-15T13:30:00Z", "end_at": "2027-01-15T15:30:00Z"}])
        lage = self.run_()
        e, = self.exam(lage, 104)
        self.assertEqual((e["datum"], e["zeit"], e["quelle"]), ("2027-01-15", "14:30–16:30", "canvas_kalender"))
        self.assertTrue(any("laut Canvas-Kalender am 15.01. 14:30" in x and "laut Syllabus am 18.01." in x for x in self.notes(lage)))
        self.assertIsNone(lage["pruefungsplan"])

    def test_without_schedule_and_calendar_entry_everything_stays_as_before(self):
        self.rule(104, [{"art": "Final", "datum": None, "zeit": None, "format": "Written"}])
        e, = self.exam(self.run_(), 104)
        self.assertEqual((e["datum"], e.get("ungefaehr")), ("2027-01-11", True))

    def test_exam_only_in_the_schedule_is_shown(self):
        self.plan()
        e, = self.exam(self.run_(), 105)
        self.assertEqual((e["art"], e["datum"], e["zeit"], e["format"]), ("Final", "2027-01-20", "10:00–12:00", "Public Speaking (Exam)"))

    def test_final_presentation_of_the_syllabus_moves_to_the_schedule_day(self):
        self.plan()
        self.rule(102, [{"art": "Final", "datum": "2027-01-19", "zeit": None, "format": "Gruppenpräsentation (Final Exam – Group presentations)"}])
        lage = self.run_()
        e, = self.exam(lage, 102)
        self.assertEqual((e["datum"], e["zeit"]), ("2027-01-12", "14:00"))
        self.assertTrue(any("laut Syllabus am 19.01." in x for x in self.notes(lage)))
        self.assertEqual([t for t in lage["termine"] if t["course_id"] == 102], [])


class Art(PlanBase):
    def test_syllabus_exam_missing_in_the_schedule_is_a_question_not_an_exam(self):
        """Last year's syllabus has an "Exam #2"; the schedule lists the course with a hand-in only."""
        self.plan()
        self.rule(101, [{"art": "Exam #2", "datum": None, "zeit": "14:00-16:00 (Vorjahr)", "format": "Multiple Choice"}])
        lage = self.run_()
        self.assertEqual(self.exam(lage, 101), [])
        kurs = next(c for c in lage["courses"] if c["id"] == 101)
        self.assertTrue(kurs["exams"][0]["nicht_im_plan"])
        self.assertNotIn("ungefaehr", kurs["exams"][0])
        self.assertTrue(any("Exam #2" in x and "nicht vorgesehen" in x and "Self Reflection" in x and "bitte bestätigen" in x
                            for x in self.notes(lage)))

    def test_a_cross_by_the_user_answers_that_question(self):
        self.plan()
        self.rule(101, [{"art": "Exam 2", "datum": None, "zeit": None, "format": "Multiple Choice"}])
        write_json(self.st.student("erledigt.json"), {"exam:101:Exam #2": {"status": "verworfen", "text": "gilt nicht"}})
        lage = self.run_()                           # the mark was made under another spelling of the same exam
        self.assertEqual(self.exam(lage, 101), [])
        self.assertEqual(self.notes(lage), [])

    def test_online_submission_becomes_the_deadline_of_its_assignment(self):
        self.plan()
        write_json(self.st.raw("101", "assignment_groups.json"), [{"name": "Self Reflection", "group_weight": 20, "assignments": [
            {"id": 7, "name": "Self Reflection ", "due_at": None, "submission_types": ["online_upload"], "points_possible": 20.0,
             "submission": {"workflow_state": "unsubmitted"}, "html_url": "https://x/7"}]}])
        lage = self.run_()
        t, = [t for t in lage["tasks"] if t["id"] == 7]
        self.assertEqual((t["due"], t["due_quelle"]), ("2027-01-11T23:00:00+01:00", "pruefungsplan"))
        self.assertNotIn("undated", t)
        self.assertEqual(self.exam(lage, 101), [])                       # a hand-in is not an exam to study for
        self.assertEqual([x for x in lage["termine"] if x["course_id"] == 101], [])

    def test_submission_without_a_matching_assignment_is_listed_as_a_date(self):
        self.plan()
        t, = [x for x in self.run_()["termine"] if x["course_id"] == 101]
        self.assertEqual((t["datum"], t["zeit"], t["art"]), ("2027-01-11", "23:00", "abgabe"))

    def test_team_presentation_is_a_project_date(self):
        self.plan()
        self.rule(103, [{"art": "Final", "datum": None, "zeit": None, "format": "Online-Prüfung, individuell (Termin Jan-2025, TBC)"}])
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "data", "course_id": 103, "task_id": 5, "titel": "Venture",
                                                                   "frist": "2027-01-11T23:59:00+01:00", "termine": [], "schritte": []}]})
        lage = self.run_()
        self.assertEqual(self.exam(lage, 103), [])                       # not "Final ca. 11.01." any more
        t, = [x for x in lage["termine"] if x["course_id"] == 103]
        self.assertEqual((t["datum"], t["zeit"], t["art"], t["quelle"]), ("2027-01-14", "09:30", "praesentation", "pruefungsplan"))
        p, = projekte.laden(self.st)["projekte"]
        self.assertEqual(p["termine"], [{"datum": "2027-01-14", "was": "Data – Excel Skills for Business (Team Presentations), 09:30 (Prüfungsplan)"}])
        self.assertEqual(read_json(self.st.system("projekte.json"))["projekte"][0]["termine"], [])      # added on read, never stored

    def test_presentation_day_stays_when_its_exam_is_dismissed(self):
        # the rules step lists the final twice (online exam + group presentation); the user dismissed "Final":
        # no exam is shown, but the presentation day of the school's schedule stays a date
        self.plan()
        self.rule(103, [{"art": "Final", "datum": None, "zeit": None, "format": "Online-Prüfung, individuell"},
                        {"art": "Final", "datum": None, "zeit": None, "format": "Gruppenpräsentation, Thema Project"}])
        write_json(self.st.student("erledigt.json"), {"exam:103:Final": {"status": "verworfen", "text": "Final = Präsentation"}})
        lage = self.run_()
        self.assertEqual(self.exam(lage, 103), [])
        t, = [x for x in lage["termine"] if x["course_id"] == 103]
        self.assertEqual((t["datum"], t["zeit"], t["art"], t["quelle"]), ("2027-01-14", "09:30", "praesentation", "pruefungsplan"))
        self.assertFalse(any("_plan" in e for c in lage["courses"] for e in c.get("exams", [])))


    def test_work_handed_in_alone_does_not_get_the_course_team(self):
        write_json(self.st.raw("groups.json"), [{"id": 1, "name": "Team 8", "course_id": 101, "mitglieder": ["A", "B"]}])
        write_json(self.st.raw("101", "assignment_groups.json"), [{"name": "G", "assignments": [
            {"id": 7, "name": "Self Reflection", "group_category_id": None}, {"id": 8, "name": "Team Project", "group_category_id": 16}]}])
        write_json(self.st.system("projekte.json"), {"projekte": [
            {"id": "allein", "course_id": 101, "task_id": 7, "titel": "Reflection", "team": [], "unbekannt": ["Team", "Gewicht"], "schritte": []},
            {"id": "team", "course_id": 101, "task_id": 8, "titel": "Project", "team": [], "unbekannt": ["Team"], "schritte": []}]})
        allein, team = projekte.laden(self.st)["projekte"]
        self.assertEqual((allein["team"], allein["unbekannt"]), ([], ["Gewicht"]))
        self.assertEqual((team["team"], team["unbekannt"]), (["A", "B"], []))


class Quelle(PlanBase):
    def test_only_the_own_year_group_counts(self):
        self.plan()
        lage = self.run_()
        plan = read_json(self.ud / "pruefungsplan.json")
        self.assertEqual(plan["jahrgang"], "WIN3")
        self.assertEqual(len(plan["eintraege"]), 6)
        self.assertNotIn("Accounting", str(plan))
        # "Statistics for Finance" of the other year group must not move the user's "Statistics" exam to 09:00
        self.assertEqual(self.exam(lage, 104)[0]["zeit"], "14:30")
        self.assertEqual(lage["pruefungsplan"]["offen"], [])

    def test_year_group_found_by_the_courses_when_no_code_is_known(self):
        write_json(self.st.system("settings.json"), {"language": "de", "layer2": {"university": "Uni"}})
        for cid, name in KURSE.items():
            write_json(self.st.raw(str(cid), "course.json"), {"name": name})
        self.plan()
        self.run_()
        self.assertEqual(read_json(self.ud / "pruefungsplan.json")["jahrgang"], "WIN3")

    def test_unknown_year_group_is_asked_not_guessed(self):
        write_json(self.st.system("settings.json"), {"language": "de", "layer2": {"university": "Uni", "programme": "ABC", "year": 1}})
        for cid, name in KURSE.items():
            write_json(self.st.raw(str(cid), "course.json"), {"name": name})
        self.plan("January 2027 Exams\n\nGroup 1\n\n15th January  14:30  Statistics (Exam)\n\nGroup 2\n\n16th January  14:30  Statistics (Exam)\n"
                  "\n18th January  10:00  Public Speaking (Exam)\n\nGroup 1\n\n19th January  10:00  Public Speaking (Exam)\n")
        self.rule(104, [{"art": "Final", "datum": None, "zeit": None, "format": "Written"}])
        lage = self.run_()
        self.assertTrue(self.exam(lage, 104)[0].get("ungefaehr"))        # as before: nothing taken from the schedule
        self.assertTrue(any("Jahrgang nicht erkannt" in x for x in self.notes(lage)))

    def test_entry_that_fits_no_course_is_an_open_question(self):
        self.plan("January 2027 Exams\n\nWIN3\n\n15th January  14:30  Statistics (Exam)\n\n16th January  09:00  Marketing (Exam)\n")
        lage = self.run_()
        n, = self.notes(lage)
        self.assertIn("Marketing (Exam)", n)
        self.assertIn("16.01.2027 09:00", n)
        self.assertIn("bitte zuordnen", n)
        self.assertIn("Widerspruch: Prüfungsplan: „Marketing (Exam)“", kontext._auto(self.st))

    def test_schedules_of_earlier_exam_periods_are_ignored(self):
        f = self.ud / "student_guide" / "dateien" / "2025-12-08_Bachelor in Sample Studies January 2026 Exams.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('---\ndatei: "Bachelor in Sample Studies January 2026 Exams.docx"\ngeaendert: "2025-12-08T08:00:00Z"\n---\n'
                     "January 2026 Exams\n\nWIN3\n\n12th January  09:00  Statistics (Exam)\n\n13th January  09:00  Public Speaking (Exam)\n",
                     encoding="utf-8")
        lage = self.run_()
        self.assertIsNone(lage["pruefungsplan"])
        self.assertFalse((self.ud / "pruefungsplan.json").exists())

    def test_word_and_pdf_of_the_same_schedule_count_once_and_a_difference_is_named(self):
        self.plan()
        self.plan(PDF, name="2026-12-01_Bachelor in Sample Studies - January 2027 Exam Schedule_2.md", typ="pdf", geaendert="2026-12-04T10:00:00Z")
        lage = self.run_()
        self.assertEqual(len(read_json(self.ud / "pruefungsplan.json")["eintraege"]), 6)
        self.assertEqual(lage["pruefungsplan"]["offen"], [])
        self.plan(PDF.replace("14:30\n\nStatistics (Exam)", "16:00\n\nStatistics (Exam)"),
                  name="2026-12-01_Bachelor in Sample Studies - January 2027 Exam Schedule_2.md", typ="pdf", geaendert="2026-12-05T10:00:00Z")
        lage = self.run_()
        self.assertEqual(self.exam(lage, 104)[0]["zeit"], "16:00")       # the newer file counts
        self.assertTrue(any("Zwei Fassungen" in x for x in self.notes(lage)))

    def test_file_is_written_once_not_on_every_run(self):
        self.plan()
        self.run_()
        f = self.ud / "pruefungsplan.json"
        erste = f.stat().st_mtime_ns
        self.run_()
        self.assertEqual(f.stat().st_mtime_ns, erste)

    def test_context_page_names_the_schedule(self):
        self.plan()
        self.run_()
        page = kontext._auto(self.st)
        self.assertIn("Amtlicher Prüfungsplan", page)
        self.assertIn("2027-01-15 14:30 (laut Prüfungsplan) · Statistics: Final", page)
        self.assertIn("2027-01-14 09:30 · Data Skills for Business: Data – Excel Skills for Business (Team Presentations) (laut Prüfungsplan)", page)


class Nebenfehler(PlanBase):
    def test_exam_days_in_the_calendar_are_not_class_days(self):
        """The school entered the finals into the course calendars – 1 of 4 days missed became 1 of 5."""
        self.plan()
        self.events(104, [{"title": "Statistics - Final Exam", "start_at": "2027-01-15T13:30:00Z", "end_at": "2027-01-15T15:30:00Z"}])
        self.events(101, [{"title": "Organisation and Leadership Behaviour - Self Reflection", "start_at": "2027-01-11T22:00:00Z",
                           "end_at": "2027-01-11T22:00:00Z", "location_name": "Online submission"}])
        lage = self.run_()
        for cid in (104, 101):
            c = next(c for c in lage["courses"] if c["id"] == cid)
            self.assertEqual(c["days_total"], 4)
            self.assertTrue(c["sessions"][-1]["pruefung"])
        self.assertEqual(lage["semester"]["end"], "2026-12-16")

    def test_midterm_in_class_takes_its_time_from_the_calendar_in_local_time(self):
        self.rule(104, [{"art": "Midterm", "datum": "2026-12-16", "zeit": None, "format": "Workshop"}])
        e, = self.exam(self.run_(), 104)
        self.assertEqual((e["zeit"], e["zeit_quelle"]), ("09:00–11:00", "canvas_kalender"))     # 08:00Z = 09:00 local

    def test_syllabus_time_outside_the_class_is_named(self):
        self.rule(104, [{"art": "Midterm", "datum": "2026-12-16", "zeit": "08:00", "format": "Workshop"}])
        lage = self.run_()
        self.assertEqual(self.exam(lage, 104)[0]["zeit"], "09:00–11:00")
        self.assertTrue(any("laut Canvas-Kalender 09:00–11:00, laut Syllabus 08:00" in x for x in self.notes(lage)))
        self.rule(104, [{"art": "Midterm", "datum": "2026-12-16", "zeit": "09:30-10:30", "format": "Workshop"}])
        lage = self.run_()                           # inside the class: the syllabus is more exact, nothing to report
        self.assertEqual(self.exam(lage, 104)[0]["zeit"], "09:30-10:30")
        self.assertEqual(self.notes(lage), [])

    def test_rules_prompt_gives_calendar_times_in_local_time(self):
        d = self.st.resolve(self.st.state()["courses"]["104"]["dir"])
        write_md(d / "syllabus.md", {"kurs": "Statistics", "stand": "2026-12-06"}, "# Syllabus\n\nFinal exam in January.")
        self.events(104, [{"title": "Statistics - Final Exam", "start_at": "2027-01-15T13:30:00Z", "end_at": "2027-01-15T15:30:00Z"}])
        with mock.patch.object(ki, "_today", lambda: TODAY):
            t, = [x for x in ki.Pipeline(self.st, log=lambda *_: None).tasks() if x.key == "kursregeln:104"]
        self.assertIn("2027-01-15 14:30  Statistics - Final Exam", t.prompt)
        self.assertNotIn("13:30", t.prompt)

    def test_rules_are_not_read_again_just_because_a_day_passed(self):
        d = self.st.resolve(self.st.state()["courses"]["104"]["dir"])

        def fp(stand, text="Final exam in January."):
            write_md(d / "syllabus.md", {"kurs": "Statistics", "stand": stand}, f"# Syllabus\n\n{text}")
            with mock.patch.object(ki, "_today", lambda: TODAY):
                return next(x for x in ki.Pipeline(self.st, log=lambda *_: None).tasks() if x.key == "kursregeln:104").fp
        a = fp("2026-12-06")
        self.assertEqual(fp("2026-12-07"), a)
        self.assertNotEqual(fp("2026-12-07", "Final exam in February."), a)

    def test_a_mark_survives_another_spelling_of_the_exam(self):
        done = {"exam:9:Exam #2": {"status": "verworfen"}, "exam:9:Midterm:2026-12-01": {"status": "verworfen"}}
        self.assertEqual(pruefung.status(done, "exam:9:Exam 2"), "verworfen")
        self.assertIsNone(pruefung.status(done, "exam:9:Exam #1"))
        self.assertIsNone(pruefung.status(done, "exam:9:Midterm"))       # the dated mark is for one of two twins only
        self.assertIsNone(pruefung.status(done, "exam:8:Exam #2"))

    def test_ta_sessions_of_both_calendars_are_optional(self):
        from syllaai import analyze
        ev = lambda t, d: {"title": t, "start_at": f"2026-12-{d}T15:15:00Z", "end_at": f"2026-12-{d}T17:15:00Z"}  # noqa: E731
        days, sessions = analyze.course_days([ev("(TA Session) BiB3_Semester1_Micro", "01"), ev("TA session: Microeconomics", "08"),
                                              ev("Microeconomics", "09"), ev("Exam: Microeconomics", "10")])
        self.assertEqual([d.day for d in days], [9, 10])
        self.assertEqual([s["optional"] for s in sessions], [True, True, False, False])


class Eval(PlanBase):
    def test_new_case_types(self):
        self.plan()
        self.rule(101, [{"art": "Exam #2", "datum": None, "zeit": None, "format": "Multiple Choice"}])
        self.rule(104, [{"art": "Final", "datum": None, "zeit": None, "format": "Written"}])
        self.run_()
        cases = [{"nr": 1, "typ": "pruefung", "kurs": "Organization and Leadership Behavior", "art": "Exam #2", "status": "nicht_vorgesehen"},
                 {"nr": 2, "typ": "termin", "kurs": "Data Skills for Business", "datum": "2027-01-14", "zeit": "09:30", "enthaelt": ["Team Presentations"]},
                 {"nr": 3, "typ": "pruefung", "kurs": "Statistics", "art": "Final", "datum": "2027-01-15", "zeit": "14:30"},
                 {"nr": 4, "typ": "pruefung", "kurs": "Statistics", "art": "Final", "status": "nicht_vorgesehen"},
                 {"nr": 5, "typ": "termin", "kurs": "Data Skills for Business", "datum": "2027-01-14", "zeit": "10:30"},
                 {"nr": 6, "typ": "termin", "kurs": "Statistics", "datum": "2027-01-14"}]
        write_json(self.st.system("eval_faelle.json"), {"faelle": cases})
        rep = evalmod.run(self.st.root)
        self.assertEqual([e["ok"] for e in rep["ergebnisse"]], [True, True, True, False, False, False])


if __name__ == "__main__":
    unittest.main()
