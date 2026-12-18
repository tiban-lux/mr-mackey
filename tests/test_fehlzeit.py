"""Absence levels (syllaai/fehlzeit.py): in the green · exactly at the limit · above the limit, and "what if I miss a day".

The mistake this fixes (user, 29.11.2026): "exactly at the limit" looked as red as "above the limit", although 15 % are
still allowed – only above it is a problem.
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

from syllaai import analyze, config as cfgmod, eval as evalmod, fehlzeit, kontext  # noqa: E402
from syllaai.storage import Store, write_json  # noqa: E402


class TestLevels(unittest.TestCase):
    def lvl(self, absent, total):
        s = fehlzeit.stand(absent, total)
        return s["stufe"], s["frei"], s["pct"]

    def test_three_levels(self):
        self.assertEqual(self.lvl(1, 14), ("ok", 1, 7.1))            # 2 of 14 days may be missed (14.3 %)
        self.assertEqual(self.lvl(2, 14), ("grenze", 0, 14.3))       # no day left – but still allowed
        self.assertEqual(self.lvl(3, 14), ("ueber", 0, 21.4))        # the third day crosses 15 %

    def test_exactly_15_percent_is_still_allowed(self):
        self.assertEqual(self.lvl(3, 20), ("grenze", 0, 15.0))
        self.assertEqual(self.lvl(4, 20), ("ueber", 0, 20.0))

    def test_just_above_the_limit_is_borderline_not_above(self):
        """User's rule (29.11.2026): 15.4 % or 16 % is borderline; "above" starts 4 points over the limit, at 19 %."""
        self.assertEqual(self.lvl(2, 13), ("grenze", 0, 15.4))
        self.assertTrue(fehlzeit.stand(2, 13)["knapp"])
        self.assertFalse(fehlzeit.stand(2, 14)["knapp"])              # 14.3 %: at the limit, not above it
        self.assertEqual(self.lvl(3, 16), ("grenze", 0, 18.8))       # 18.75 % – still below 19
        self.assertEqual(self.lvl(19, 100), ("ueber", 0, 19.0))      # exactly 19 % counts as above
        self.assertEqual(self.lvl(18, 100), ("grenze", 0, 18.0))
        self.assertIn("knapp über 15 %", fehlzeit.satz("W&P", fehlzeit.kurs(2, 13)))

    def test_short_course_has_no_free_day_from_the_start(self):
        self.assertEqual(self.lvl(0, 6), ("grenze", 0, 0.0))         # one day of six would already be 16.7 %

    def test_removal_line(self):
        s = fehlzeit.stand(2, 8)                                     # 25 %; 3 of 8 = 37.5 % still below 40 %, 4 of 8 = 50 %
        self.assertEqual((s["stufe"], s["bis_aus"], s["aus"]), ("ueber", 1, False))
        self.assertEqual((fehlzeit.stand(4, 8)["bis_aus"], fehlzeit.stand(4, 8)["aus"]), (0, True))

    def test_not_measured(self):
        self.assertIsNone(fehlzeit.stand(None, 14))
        self.assertIsNone(fehlzeit.stand(1, 0))

    def test_thresholds_from_the_syllabus_text(self):
        self.assertEqual(fehlzeit.schwellen({"schwellen": "15 % / 40 %"}), (15.0, 40.0))
        self.assertEqual(fehlzeit.schwellen({"schwellen": "20% / 50%"}), (20.0, 50.0))
        self.assertEqual(fehlzeit.schwellen({"schwellen": "unbekannt"}), (15.0, 40.0))
        # W&P: grade steps between the limit and the removal line – removal stays at 40 % (seen 16.12.2026: was 20 %)
        self.assertEqual(fehlzeit.schwellen({"schwellen": "15 % / 20 % / 25 % / 30 % / 40 %"}), (15.0, 40.0))
        self.assertEqual(fehlzeit.schwellen(None), (15.0, 40.0))
        self.assertEqual(fehlzeit.kurs(2, 10, {"schwellen": "20 % / 50 %"})["stufe"], "grenze")

    def test_what_if_one_more_day(self):
        k = fehlzeit.kurs(2, 14)
        self.assertEqual(k["wenn"], {"pct": 21.4, "stufe": "ueber", "knapp": False, "frei": 0, "aus": False})
        self.assertEqual(fehlzeit.kurs(0, 14)["wenn"]["stufe"], "ok")
        self.assertIsNone(fehlzeit.kurs(3, 3)["wenn"])               # nothing left to miss

    def test_plain_sentence(self):
        de = fehlzeit.satz("W&P", fehlzeit.kurs(2, 14))
        self.assertIn("14,3 % – an der Grenze (kein Fehltag mehr frei, aber noch kein Problem)", de)
        self.assertIn("noch ein Fehltag → 21,4 % (über der Grenze)", de)
        self.assertIn("at the limit", fehlzeit.satz("W&P", fehlzeit.kurs(2, 14), de=False))
        self.assertIn("1 Fehltag frei", fehlzeit.satz("X", fehlzeit.kurs(1, 14)))
        self.assertIn("Ausschluss", fehlzeit.satz("X", fehlzeit.kurs(4, 8)))


class TestExcused(unittest.TestCase):
    """User, 01.12.2026: 2 of 8 days missed (25 %), the first one a doctor's appointment. Roll Call keeps counting both,
    the rule allows 15 % of excused absence – so the percentage stays, but it is not shown as a problem."""

    def test_percentage_stays_level_is_milder(self):
        f = fehlzeit.kurs(2, 8, None, 1)
        self.assertEqual((f["pct"], f["stufe"], f["entschuldigt"], f["ohne"], f.get("mild")), (25.0, "grenze", 1, 12.5, True))
        self.assertEqual(fehlzeit.kurs(2, 8)["stufe"], "ueber")                    # without the note: as before
        self.assertNotIn("entschuldigt", fehlzeit.kurs(2, 8))

    def test_unexcused_days_alone_above_the_limit_stay_red(self):
        f = fehlzeit.kurs(4, 14, None, 1)                                          # 3 unexcused of 14 = 21.4 %
        self.assertEqual((f["stufe"], f.get("mild")), ("ueber", None))

    def test_removal_line_is_never_softened(self):
        f = fehlzeit.kurs(4, 8, None, 3)                                           # 50 % – above 40 %, whatever the reason
        self.assertEqual((f["stufe"], f["aus"]), ("ueber", True))

    def test_more_excused_than_missed_is_capped(self):
        self.assertEqual(fehlzeit.kurs(1, 14, None, 5)["entschuldigt"], 1)
        self.assertNotIn("entschuldigt", fehlzeit.kurs(0, 14, None, 2))

    def test_what_if_one_more_day(self):
        self.assertEqual(fehlzeit.kurs(2, 8, None, 1)["wenn"]["stufe"], "ueber")   # a second unexcused day: 2 of 8 = 25 %
        self.assertEqual(fehlzeit.kurs(1, 14, None, 1)["wenn"]["stufe"], "grenze") # 2 of 14 = 14.3 % – the count stays

    def test_plain_sentence(self):
        s = fehlzeit.satz("CT", fehlzeit.kurs(2, 8, None, 1))
        self.assertIn("CT: 25,0 % – an der Grenze (nur wegen entschuldigter Fehltage über 15 %)", s)
        self.assertIn("davon 1 Fehltag entschuldigt (ohne: 12,5 %) – über 15 % entscheidet der Dozent", s)
        self.assertIn("1 missed day excused (without: 12.5 %)", fehlzeit.satz("CT", fehlzeit.kurs(2, 8, None, 1), de=False))

    def test_in_the_run_and_on_the_page(self):
        from syllaai import dashboard
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        st = Store(tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de"})
        cdir = st.course_dir("CT")
        cdir.mkdir(parents=True, exist_ok=True)
        st.save_state({"courses": {"7": {"name": "CT", "info": False, "dir": st.rel(cdir)}}})
        write_json(st.raw("7", "events.json"), [{"title": "Class", "start_at": f"2026-10-{d:02d}T09:00:00+02:00", "end_at": None} for d in range(1, 9)])
        write_json(st.raw("7", "assignment_groups.json"), [])
        write_json(st.system("anwesenheit.json"), {"stand": "2026-12-01", "kurse": {"7": {"abwesend": 2}}})
        write_json(st.system("kursregeln.json"), {"7": {"anwesenheit": {"schwellen": "15 % / 40 %", "folge": "Abzug", "wortlaut": "x"}}})
        lage = analyze.run(st, today=date(2026, 12, 1), log=lambda *a: None)
        self.assertEqual((lage["courses"][0]["absence_status"], lage["courses"][0]["excused"]), ("ueber", 0))
        write_json(st.student(fehlzeit.DATEI), {"kurse": {"7": {"entschuldigt": 1, "text": "Arzttermin"}}})
        # a device with the older version wrote lage.json: the page of this device still shows the excused day
        seite = dashboard.page(st)
        self.assertIn('"excused": 1', seite.replace('"excused":1', '"excused": 1'))
        c = analyze.run(st, today=date(2026, 12, 1), log=lambda *a: None)["courses"][0]
        self.assertEqual((c["absence_pct"], c["absence_status"], c["excused"], c["absent"]), (25.0, "grenze", 1, 2))
        self.assertEqual([w for w in analyze.run(st, today=date(2026, 12, 1), log=lambda *a: None)["warnings"] if w["type"] == "absence"], [])


class TestInTheRun(unittest.TestCase):
    """Through analyze.run: three courses with 14 class days each – 1, 2 and 3 days missed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        p = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")
        p.start()
        self.addCleanup(p.stop)
        st = self.st = Store(self.tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de"})
        courses = {}
        for cid, name in (("101", "Green"), ("102", "Edge"), ("103", "Over")):
            cdir = st.course_dir(name)
            cdir.mkdir(parents=True, exist_ok=True)
            courses[cid] = {"name": name, "info": False, "dir": st.rel(cdir)}
            write_json(st.raw(cid, "events.json"), [{"title": "Class", "start_at": f"2026-09-{d:02d}T09:00:00+02:00", "end_at": None}
                                                    for d in range(1, 15)])
            write_json(st.raw(cid, "assignment_groups.json"), [])
        st.save_state({"courses": courses})
        write_json(st.system("anwesenheit.json"), {"stand": "2026-11-27", "kurse": {"101": {"abwesend": 1}, "102": {"abwesend": 2}, "103": {"abwesend": 3}}})
        write_json(st.system("kursregeln.json"), {c: {"anwesenheit": {"schwellen": "15 % / 40 %", "folge": "Abzug", "wortlaut": "x"}} for c in courses})
        self.lage = analyze.run(st, today=date(2026, 11, 28), log=lambda *a: None)
        self.by = {c["name"]: c for c in self.lage["courses"]}

    def test_course_fields(self):
        self.assertEqual([(n, c["absence_status"], c["buffer_days"], c["absence_pct"]) for n, c in self.by.items()],
                         [("Green", "ok", 1, 7.1), ("Edge", "grenze", 0, 14.3), ("Over", "ueber", 0, 21.4)])
        self.assertEqual(self.by["Edge"]["fehlzeit"]["wenn"]["stufe"], "ueber")
        self.assertEqual(self.by["Green"]["fehlzeit"]["wenn"]["stufe"], "grenze")

    def test_only_above_the_limit_is_a_warning(self):
        self.assertEqual([(w["course"], w["status"]) for w in self.lage["warnings"] if w["type"] == "absence"], [("Over", "ueber")])

    def test_context_page_names_the_three_levels(self):
        kontext.write(self.st)
        text = (self.st.root / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Over: 21,4 % – über der Grenze", text)
        self.assertIn("Edge: 14,3 % – an der Grenze (kein Fehltag mehr frei, aber noch kein Problem)", text)
        self.assertIn("Green: 7,1 % – im grünen Bereich (1 Fehltag frei)", text)
        self.assertLess(text.index("Over: 21,4"), text.index("Edge: 14,3"))                  # the problem first
        self.assertNotIn("Fehlzeit kritisch", text)

    def test_eval_case(self):
        cases = [{"nr": 1, "typ": "fehlzeit", "kurs": "Edge", "stufe": "grenze", "frei": 0, "prozent": 14.3, "wenn_prozent": 21.4,
                  "wenn_stufe": "ueber", "frage": "?", "antwort": "!"},
                 {"nr": 2, "typ": "fehlzeit", "kurs": "Edge", "stufe": "ueber", "frage": "?", "antwort": "!"}]
        write_json(self.st.system(evalmod.DATEI), {"faelle": cases})
        rep = evalmod.run(self.st.root)
        self.assertEqual([e["ok"] for e in rep["ergebnisse"]], [True, False])
        self.assertIn("14.3 % · grenze · 0 frei", rep["ergebnisse"][0]["ist"])


class TestBriefingWording(unittest.TestCase):
    def test_weekly_status_tells_the_levels_apart(self):
        from datetime import datetime
        from syllaai import briefing
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        st = Store(tmp / "SyllaAI")
        st.init("de")
        write_json(st.system("settings.json"), {"language": "de"})
        write_json(st.system("lage.json"), {"courses": [
            {"id": 1, "name": "Edge Course", "sessions": [], "absence_status": "grenze", "absence_pct": 14.3},
            {"id": 2, "name": "Over Course", "sessions": [], "absence_status": "ueber", "absence_pct": 21.4}], "tasks": [], "exams": []})
        text = briefing.build(st, today=date(2026, 11, 30), weekly=True, save=False)["text"]
        self.assertIn("21,4 % Fehlzeit – über der Grenze", text)
        self.assertIn("14,3 % Fehlzeit – an der Grenze, kein Fehltag mehr frei", text)
        self.assertLess(text.index("21,4 %"), text.index("14,3 %"))


class TestScriptMirror(unittest.TestCase):
    def test_same_levels_in_python_and_in_the_page(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        body = (Path(__file__).resolve().parent.parent / "syllaai" / "assets" / "_body.html").read_text(encoding="utf-8")
        self.assertTrue("/*FZ:START*/" in body, "absence formula not found in the page")
        js = body.split("/*FZ:START*/", 1)[1].split("/*FZ:END*/", 1)[0]
        jobs = [[a, t, lim, aus] for t in range(1, 31) for a in range(0, t + 1) for lim, aus in ((15, 40), (20, 50))]
        r = subprocess.run([node, "-e", js + "\nconsole.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(j=>FZ.stand(...j))))"],
                           input=json.dumps(jobs), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        for job, got in zip(jobs, json.loads(r.stdout)):
            self.assertEqual(fehlzeit.stand(*job), got, job)


if __name__ == "__main__":
    unittest.main(verbosity=2)
