"""Grade calculator (syllaai/noten.py): what is safe, what is possible, what is needed – and what is unknown.

The numbers are checked by hand in the comments. The dashboard repeats the two formulas in JavaScript for the live
sliders; TestScriptMirror runs both on the same data (needs node, skipped without it).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import analyze, config as cfgmod, eval as evalmod, kontext, noten  # noqa: E402
from syllaai.storage import Store, write_json  # noqa: E402

POSTED = "2026-11-09T16:00:00Z"


def asg(i, name, points=20.0, score=None, state="unsubmitted", posted=None, types=("online_upload",), **sub):
    return {"id": i, "name": name, "due_at": None, "submission_types": list(types), "points_possible": points,
            "submission": {"workflow_state": state, "score": score, "posted_at": posted, **sub}}


def graded(i, name, score, points=20.0, **sub):
    return asg(i, name, points, score, "graded", POSTED, **sub)


def grp(name, weight, *assignments):
    return {"name": name, "group_weight": weight, "assignments": list(assignments)}


def micro():
    """Mid-term 11/20 counts 20 %; participation 15 %, project 35 %, final 30 % are open."""
    return [grp("Attendance", 0, asg(1, "Roll Call Attendance", 100.0, state="graded", types=("external_tool",))),
            grp("Class Participation", 15),
            grp("Team project and peer review", 35, asg(2, "Team Project", 0.0)),
            grp("Midterm Examination", 20, graded(3, "Midterm examination", 11.0),
                asg(4, "Midterm examination: Mitigating circumstances")),
            grp("Final Examination ", 30)]


class TestParts(unittest.TestCase):
    def test_status_of_every_part(self):
        n = noten.rechner(micro())
        self.assertEqual(n["quelle"], "canvas")
        self.assertEqual([(t["name"], t["gewicht"], t["status"]) for t in n["teile"]],
                         [("Class Participation", 15.0, "offen"), ("Team project and peer review", 35.0, "offen"),
                          ("Midterm Examination", 20.0, "benotet"), ("Final Examination", 30.0, "offen")])
        mid = n["teile"][2]
        self.assertEqual((mid["note20"], mid["bekannt"], mid["art"]), (11.0, 1.0, "midterm"))   # the mitigating twin never counts
        self.assertEqual(n["luecken"], [])

    def test_graded_but_not_released_is_named(self):
        n = noten.rechner([grp("Midterm 1", 30, asg(1, "Midterm 1", 60.0, state="graded")), grp("Final Exam", 70)])
        self.assertEqual(n["teile"][0]["status"], "verdeckt")
        self.assertIn({"art": "verdeckt", "teil": "Midterm 1"}, n["luecken"])
        self.assertEqual((n["sicher20"], n["max20"], n["bisher20"]), (0.0, 20.0, None))        # nothing is counted as known

    def test_grade_of_an_older_hand_in_is_flagged(self):
        n = noten.rechner([grp("Practical", 40, graded(1, "Submission", 1.0, grade_matches_current_submission=False)),
                           grp("Final Exam", 60)])
        self.assertTrue(n["teile"][0]["posten"][0]["veraltet"])
        self.assertIn({"art": "veraltet", "teil": "Practical", "posten": "Submission"}, n["luecken"])
        self.assertEqual(n["sicher20"], 0.4)                                                   # still counted: 40 % × 1/20

    def test_part_with_more_grades_to_come(self):
        # points known: 10 of 30 points are graded -> one third of the part is known, the rest is open
        n = noten.rechner([grp("Assignments", 60, graded(1, "Essay 1", 8.0, 10.0), asg(2, "Essay 2", 20.0)), grp("Final Exam", 40)])
        t = n["teile"][0]
        self.assertEqual((t["status"], t["bekannt"]), ("teilweise", round(10 / 30, 4)))
        self.assertAlmostEqual(n["sicher20"], 60 * (1 / 3) * 0.8 / 100 * 20, places=2)         # 3.2
        self.assertAlmostEqual(n["offen_gewicht"], 40 + 40, places=1)
        # points unknown (0): the current ratio stands for the whole part, marked as provisional
        n = noten.rechner([grp("Assignments", 60, graded(1, "Essay 1", 8.0, 10.0), asg(2, "Essay 2", 0.0)), grp("Final Exam", 40)])
        self.assertEqual((n["teile"][0]["bekannt"], n["teile"][0]["vorlaeufig"]), (1.0, True))
        self.assertIn("vorlaeufig", [l["art"] for l in n["luecken"]])

    def test_completion_marks_are_neither_grades_nor_open_grades(self):
        done = asg(1, "Chapter 1", 0.0, 0.0, "graded", POSTED, types=("online_text_entry",))
        n = noten.rechner([grp("Participation", 20, done), grp("Midterm", 80, graded(2, "Midterm", 12.0), done)])
        self.assertEqual([t["status"] for t in n["teile"]], ["offen", "benotet"])

    def test_exam_filed_in_a_group_without_weight_counts_for_its_part(self):
        n = noten.rechner([grp("Attendance", 0, graded(1, "Mid-term SP", 14.75, 0.0)), grp("Mid-term assessment", 20), grp("Final Exam", 80)])
        self.assertEqual((n["teile"][0]["status"], n["teile"][0]["note20"]), ("benotet", 14.75))
        self.assertIn("skala_angenommen", [l["art"] for l in n["luecken"]])                    # 0 possible points -> out of 20, said openly


class TestKorrektur(unittest.TestCase):
    def test_typo_in_possible_points_is_fixed(self):
        """Mid-term 45 entered out of 60, the test had 50 points: 45/60 = 15.0 / 20 -> 45/50 = 18.0 / 20."""
        groups = [grp("Midterm", 30, graded(7, "Midterm 1", 45.0, points=60.0)), grp("Final", 70)]
        self.assertEqual(noten.rechner(groups)["bisher20"], 15.0)
        groups = noten.korrigieren(groups, {"7": {"von": 50, "grund": "Test hatte 50 Punkte"}})
        n = noten.rechner(groups)
        self.assertEqual(n["bisher20"], 18.0)
        self.assertEqual(n["teile"][0]["posten"][0], {"id": 7, "name": "Midterm 1", "score": 45.0, "points": 50.0,
                                                      "korrigiert": True})

    def test_score_fix_and_nothing_without_a_file(self):
        groups = [grp("Midterm", 30, graded(7, "Midterm 1", 12.0))]
        self.assertIs(noten.korrigieren(groups, None), groups)
        self.assertEqual(noten.rechner(noten.korrigieren(groups, {"7": {"punkte": 14}}))["bisher20"], 14.0)
        self.assertEqual(noten.rechner(noten.korrigieren(groups, {"99": {"von": 50}}))["bisher20"], 14.0)  # other id: no change


class TestNumbers(unittest.TestCase):
    def test_safe_possible_and_needed_average(self):
        n = noten.rechner(micro())
        self.assertEqual((n["sicher20"], n["max20"], n["bisher20"], n["offen_gewicht"]), (2.2, 18.2, 11.0, 80.0))
        need = {z["ziel"]: (z["status"], z["noetig20"]) for z in n["ziele"]}
        self.assertEqual(need[10.0], ("offen", 9.8))            # (10 − 2.2) / 0.8 = 9.75 -> shown as 9.8, never too low
        self.assertEqual(need[18.0], ("offen", 19.8))           # (18 − 2.2) / 0.8 = 19.75
        self.assertEqual(noten.auf1(9.75), 9.8)
        self.assertEqual(noten.auf1(10.0), 10.0)

    def test_needed_in_the_final_with_the_rest_as_so_far(self):
        n = noten.rechner(micro())
        self.assertEqual(n["teile"][n["fokus"]]["name"], "Final Examination")
        f = {z["ziel"]: z for z in n["fokus_ziele"]}
        # rest (50 %) at 11.0 -> 5.5 points; with the 2.2 safe: 7.7; pass needs 10 -> 2.3 of the final's 6 points = 7.67 / 20
        self.assertEqual((f[10.0]["status"], f[10.0]["noetig20"], f[10.0]["annahme20"], f[10.0]["annahme"]), ("offen", 7.7, 11.0, "bisher"))
        self.assertEqual(f[14.0]["status"], "unmoeglich")       # 7.7 + 6 = 13.7 at best
        self.assertEqual(f[14.0]["max20"], 13.7)

    def test_own_assumptions(self):
        t = noten.rechner(micro())["teile"]
        # participation 16, project 14 -> 2.4 + 4.9 + 2.2 = 9.5; final needs 0.5 of 6 points = 1.67 -> 1.7
        r = noten.noetig(t, 10.0, 3, {0: 16, 1: 14})
        self.assertEqual((r["status"], r["noetig20"]), ("offen", 1.7))
        self.assertEqual(noten.stand(t, {0: 16, 1: 14, 3: 12})["prognose20"], 13.1)
        self.assertIsNone(noten.stand(t, {0: 16})["prognose20"])                              # not every open part has a value
        self.assertEqual(noten.stand(t, {0: 16, 1: 14, 3: 12, 2: 20})["prognose20"], 14.9)    # what if the mid-term were re-graded

    def test_already_safe_and_no_longer_possible(self):
        g = [grp("Midterm", 60, graded(1, "Midterm", 18.0)), grp("Final Exam", 40)]
        n = noten.rechner(g)
        self.assertEqual({z["ziel"]: z["status"] for z in n["ziele"]}[10.0], "sicher")         # 10.8 are safe
        g = [grp("Midterm", 60, graded(1, "Midterm", 2.0)), grp("Final Exam", 40)]
        n = noten.rechner(g)
        z = {z["ziel"]: z for z in n["ziele"]}
        self.assertEqual((z[10.0]["status"], z[10.0]["max20"]), ("unmoeglich", 9.2))           # 1.2 + 8.0
        self.assertIn("nicht mehr möglich", noten.satz({"noten": n}))

    def test_everything_graded(self):
        n = noten.rechner([grp("Midterm", 50, graded(1, "Midterm", 12.0)), grp("Final Exam", 50, graded(2, "Final", 15.0))])
        self.assertEqual((n["sicher20"], n["max20"], n["fokus"]), (13.5, 13.5, None))
        self.assertEqual(n["ziele"][0]["status"], "fertig")


class TestPassRule(unittest.TestCase):
    def test_minimum_in_the_final_decides(self):
        rule = {"wortlaut": "A minimum score of 50% on the final exam is required to pass the course.", "gilt_fuer": "Final Exam"}
        g = [grp("Midterm", 60, graded(1, "Midterm", 16.0)), grp("Final Exam", 40)]
        n = noten.rechner(g, pass_rules=rule)
        self.assertEqual([t["mind20"] for t in n["teile"]], [None, 10.0])
        f = n["fokus_ziele"][0]
        # by the numbers 0.4 points of the final's 8 would do (1.0 / 20) – the course rule asks for 10 / 20
        self.assertEqual((f["status"], f["noetig20"], f["regel"]), ("offen", 10.0, True))
        self.assertEqual(n["ziele"][0]["noetig20"], 1.0)                                       # the plain average is shown too

    def test_rule_names_several_parts_but_not_the_peer_review(self):
        rule = {"wortlaut": "A minimum of 50% must be achieved.",
                "gilt_fuer": "Midterm und Final Exam (je Test mind. 50 %) sowie das Group Project (mind. 50 %)"}
        g = [grp("Class Participation", 20), grp("Group Project and Presentation", 18), grp("Midterm 1", 30),
             grp("Group Project Peer Review", 2), grp("Final Exam", 30)]
        n = noten.rechner(g, pass_rules=rule)
        self.assertEqual([t["mind20"] for t in n["teile"]], [None, 10.0, 10.0, None, 10.0])

    def test_minimum_not_the_weight_in_the_same_sentence(self):
        """MF wording: the weight (30 %) comes before the minimum (50 %) – the minimum is 10 / 20, not 6 / 20."""
        rule = {"wortlaut": "Every test represents 30% of a student’s final grade (30 points). A minimum of 50% must be "
                            "achieved. | Group Project (20%) … A minimum of 50% must be achieved.",
                "gilt_fuer": "Midterm- und Final-Test (je mind. 50 %) sowie das Gruppenprojekt (mind. 50 %)"}
        g = [grp("Group Project and Presentation", 18), grp("Midterm 1", 30), grp("Final Exam", 30)]
        n = noten.rechner(g, pass_rules=rule)
        self.assertEqual([t["mind20"] for t in n["teile"]], [10.0, 10.0, 10.0])

    def test_rule_for_a_part_without_weight_is_said_not_applied(self):
        rule = {"wortlaut": "A minimum score of 50% on the final exam is required to pass the course.", "gilt_fuer": "Final Exam (40 %)"}
        g = [grp("Midterm", 30, graded(1, "Midterm-Quiz", 16.0)), grp("Group Project", 70)]
        n = noten.rechner(g, pass_rules=rule, exams=[{"art": "Midterm"}, {"art": "Final", "format": "online"}])
        self.assertEqual([t["mind20"] for t in n["teile"]], [None, None])                      # "final exam" is not "any exam"
        arten = [l["art"] for l in n["luecken"]]
        self.assertIn("regel_ohne_teil", arten)
        self.assertIn({"art": "pruefung_ohne_gewicht", "pruefung": "Final"}, n["luecken"])

    def test_part_below_its_minimum(self):
        rule = {"wortlaut": "Each exam must be passed with at least 50%.", "gilt_fuer": "alle Prüfungen"}
        n = noten.rechner([grp("Midterm", 50, graded(1, "Midterm", 8.0)), grp("Final Exam", 50)], pass_rules=rule)
        self.assertIn({"art": "unter_grenze", "teil": "Midterm", "note20": 8.0, "mind20": 10.0}, n["luecken"])

    def test_final_that_is_a_presentation_belongs_to_the_project(self):
        n = noten.rechner([grp("Midterm", 35), grp("Team Project", 65)], exams=[{"art": "Final", "format": "Gruppenpräsentation"}])
        self.assertEqual(n["luecken"], [])


class TestWeights(unittest.TestCase):
    def test_no_weights_anywhere(self):
        n = noten.rechner([grp("Assignments", 0, graded(1, "Essay", 12.0))])
        self.assertEqual((n["teile"], n["sicher20"], n["fokus"]), ([], None, None))
        self.assertEqual(n["luecken"][0]["art"], "keine_gewichte")
        self.assertIsNone(noten.satz({"noten": n}))

    def test_syllabus_weights_when_canvas_has_none(self):
        g = [grp("Assignments", 0, graded(1, "Midterm Exam", 12.0), graded(2, "Group Project Report", 15.0))]
        n = noten.rechner(g, {"Midterm": 30, "Group Project": 30, "Final Exam": 40})
        self.assertEqual(n["quelle"], "syllabus")
        self.assertEqual([(t["name"], t["note20"]) for t in n["teile"]], [("Midterm", 12.0), ("Group Project", 15.0), ("Final Exam", None)])
        self.assertEqual(n["sicher20"], 8.1)                                                   # 3.6 + 4.5
        self.assertEqual(n["luecken"][0]["art"], "quelle_syllabus")

    def test_weights_that_do_not_add_up(self):
        n = noten.rechner([grp("Midterm", 30, graded(1, "Midterm", 10.0)), grp("Final Exam", 50)])
        self.assertIn({"art": "gewichte_summe", "summe": 80.0}, n["luecken"])
        self.assertEqual((n["sicher20"], n["max20"]), (3.75, 16.25))                           # of the 80 % that are there

    def test_grade_in_a_group_without_weight(self):
        n = noten.rechner([grp("Extra", 0, graded(1, "Bonus task", 18.0)), grp("Final Exam", 100)])
        self.assertIn({"art": "ohne_gewicht", "posten": "Bonus task"}, n["luecken"])
        self.assertEqual(n["sicher20"], 0.0)

    def test_every_gap_has_a_plain_text(self):
        for art in ("keine_gewichte", "quelle_syllabus", "gewichte_summe", "ohne_gewicht", "regel_ohne_teil", "verdeckt",
                    "vorlaeufig", "veraltet", "skala_angenommen", "unter_grenze", "pruefung_ohne_gewicht"):
            for de in (True, False):
                t = noten.luecke_text({"art": art, "teil": "T", "posten": "P", "pruefung": "X", "summe": 80.0, "note20": 8.0, "mind20": 10.0}, de)
                self.assertNotIn("{", t)
                self.assertGreater(len(t), 15)


class TestInTheRun(unittest.TestCase):
    """Through analyze.run: lage.json, the context page for the user's Claude and the eval."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        p = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")
        p.start()
        self.addCleanup(p.stop)
        st = self.st = Store(self.tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de"})
        cdir = st.course_dir("Test Course")
        cdir.mkdir(parents=True, exist_ok=True)
        st.save_state({"courses": {"100": {"name": "Test Course", "info": False, "dir": st.rel(cdir)}}})
        write_json(st.raw("100", "events.json"), [{"title": "Class", "start_at": "2026-09-14T09:00:00+02:00", "end_at": None}])
        write_json(st.raw("100", "assignment_groups.json"), micro())
        write_json(st.system("kursregeln.json"), {"100": {"pruefungen": [{"art": "Midterm", "datum": "2026-10-19", "format": "x"},
                                                                         {"art": "Final", "datum": None, "format": "written"}]}})
        self.lage = analyze.run(st, today=date(2026, 11, 28), log=lambda *a: None)

    def test_course_carries_the_calculator(self):
        c = self.lage["courses"][0]
        self.assertEqual((c["grade20"], c["noten"]["sicher20"], c["noten"]["max20"]), (11.0, 2.2, 18.2))
        self.assertEqual(c["grade_parts"][0]["name"], "Midterm examination")

    def test_context_page_says_what_is_needed(self):
        kontext.write(self.st)
        text = (self.st.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Notenrechner", text)
        self.assertIn("sicher 2.2 · höchstens 18.2", text)
        self.assertIn("in „Final Examination“ mind. 7,7 / 20", text)

    def test_eval_case(self):
        cases = [{"nr": 1, "typ": "notenrechner", "kurs": "Test Course", "sicher": 2.2, "max": 18.2, "bestehen": "offen",
                  "bestehen_rest": 9.8, "teil": "Final", "teil_noetig": 7.7, "keine_luecken": ["verdeckt"], "frage": "?", "antwort": "!"},
                 {"nr": 2, "typ": "notenrechner", "kurs": "Test Course", "sicher": 5.0, "luecken": ["verdeckt"], "frage": "?", "antwort": "!"}]
        write_json(self.st.system(evalmod.DATEI), {"faelle": cases})
        rep = evalmod.run(self.st.root)
        self.assertEqual([e["ok"] for e in rep["ergebnisse"]], [True, False])
        self.assertEqual(len(rep["ergebnisse"][1]["fehler"]), 2)
        self.assertIn("sicher 2.2", rep["ergebnisse"][0]["ist"])


class TestScriptMirror(unittest.TestCase):
    """The dashboard repeats stand() and noetig() for the sliders – both must give the same numbers."""

    def test_same_numbers_in_python_and_in_the_page(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        body = (Path(__file__).resolve().parent.parent / "syllaai" / "assets" / "_body.html").read_text(encoding="utf-8")
        self.assertTrue("/*NR:START*/" in body, "calculator formulas not found in the page")
        js = body.split("/*NR:START*/", 1)[1].split("/*NR:END*/", 1)[0]
        rule = {"wortlaut": "A minimum of 50% on the final exam.", "gilt_fuer": "Final Exam"}
        sets = [noten.rechner(micro())["teile"],
                noten.rechner([grp("Assignments", 60, graded(1, "E1", 8.0, 10.0), asg(2, "E2", 20.0)), grp("Final Exam", 40)], pass_rules=rule)["teile"],
                noten.rechner([grp("Midterm", 60, graded(1, "Midterm", 18.0)), grp("Final Exam", 40)], pass_rules=rule)["teile"],
                noten.rechner([grp("Midterm", 30, graded(1, "Midterm", 2.0)), grp("Final Exam", 50)])["teile"]]
        jobs = []
        for teile in sets:
            for x in ({}, {"0": 16, "1": 14}, {"0": 3.5, "1": 20, "2": 9}):
                jobs.append({"teile": teile, "x": x})
        script = js + """
const jobs=JSON.parse(require('fs').readFileSync(0,'utf8'));
console.log(JSON.stringify(jobs.map(j=>({stand:NR.stand(j.teile,j.x),alle:[10,14,18].map(z=>NR.noetig(j.teile,z,null,j.x)),
 teil:j.teile.map((t,i)=>[10,14].map(z=>NR.noetig(j.teile,z,i,j.x)))}))));"""
        r = subprocess.run([node, "-e", script], input=json.dumps(jobs), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        out = json.loads(r.stdout)

        def same(a, b, where):
            self.assertEqual(set(a), set(b), where)
            for k in a:
                if isinstance(a[k], (int, float)) and not isinstance(a[k], bool) and b[k] is not None:
                    self.assertAlmostEqual(a[k], b[k], delta=0.011, msg=f"{where} {k}")
                else:
                    self.assertEqual(a[k], b[k], f"{where} {k}")
        for job, res in zip(jobs, out):
            x = {int(k): v for k, v in job["x"].items()}
            same(noten.stand(job["teile"], x), res["stand"], "stand")
            for z, got in zip((10, 14, 18), res["alle"]):
                same(noten.noetig(job["teile"], z, None, x), got, f"noetig {z}")
            for i, per in enumerate(res["teil"]):
                for z, got in zip((10, 14), per):
                    same(noten.noetig(job["teile"], z, i, x), got, f"noetig {z} teil {i}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
