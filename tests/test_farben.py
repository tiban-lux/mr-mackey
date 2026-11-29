"""Course colours from Canvas (syllaai/farben.py) – the same colour for a course everywhere."""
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

from syllaai import analyze, config as cfgmod, crawl, eval as evalmod, farben  # noqa: E402
from syllaai.storage import Store, read_json, write_json  # noqa: E402


class FakeCanvas:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def get_all(self, url, params=None):
        self.asked.append(url)
        return self.answer


class TestColours(unittest.TestCase):
    def test_only_valid_hex_colours_of_courses(self):
        got = farben.from_canvas({"custom_colors": {"course_1": "#ABCDEF", "course_2": "0a0", "course_3": "red; x:url(evil)",
                                                    "user_9": "#4a76b2", "group_5": "#1d8185"}})
        self.assertEqual(got, {"course_1": "#abcdef", "course_2": "#00aa00"})
        self.assertEqual(farben.from_canvas({"_status": 401}), {})
        self.assertEqual(farben.from_canvas([]), {})

    def test_canvas_colour_wins_and_the_rest_is_stable(self):
        a = farben.kursfarben(["12", "7", "30"], {"course_7": "#0b9be3"})
        self.assertEqual(a["7"], {"color": "#0b9be3", "src": "canvas"})
        self.assertEqual((a["12"]["src"], a["30"]["src"]), ("auto", "auto"))
        self.assertEqual(len({v["color"] for v in a.values()}), 3)                       # no colour twice
        self.assertNotIn("#0b9be3", (a["12"]["color"], a["30"]["color"]))                # the Canvas colour is not handed out again
        self.assertEqual(a, farben.kursfarben(["30", "7", "12"], {"course_7": "#0b9be3"}))   # same result in any order

    def test_fetch_keeps_the_last_colours_when_canvas_does_not_answer(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        st = Store(tmp / "SyllaAI")
        st.init("de")
        cv = FakeCanvas({"custom_colors": {"course_100": "#91349B"}})
        self.assertEqual(crawl.save_colors(cv, st), 1)
        self.assertEqual(cv.asked, ["users/self/colors"])
        self.assertEqual(read_json(st.raw("colors.json")), {"course_100": "#91349b"})
        self.assertEqual(crawl.save_colors(FakeCanvas({"_status": 403}), st), 0)
        self.assertEqual(read_json(st.raw("colors.json")), {"course_100": "#91349b"})    # still there


class TestInTheRun(unittest.TestCase):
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
        for cid, name in (("100", "With Colour"), ("101", "Without Colour")):
            cdir = st.course_dir(name)
            cdir.mkdir(parents=True, exist_ok=True)
            courses[cid] = {"name": name, "info": False, "dir": st.rel(cdir)}
            write_json(st.raw(cid, "events.json"), [])
            write_json(st.raw(cid, "assignment_groups.json"), [])
        st.save_state({"courses": courses})
        write_json(st.raw("colors.json"), {"course_100": "#91349b"})
        self.lage = analyze.run(st, today=date(2026, 11, 28), log=lambda *a: None)

    def test_every_course_has_a_colour(self):
        by = {c["name"]: (c["color"], c["color_src"]) for c in self.lage["courses"]}
        self.assertEqual(by["With Colour"], ("#91349b", "canvas"))
        self.assertEqual(by["Without Colour"][1], "auto")
        self.assertRegex(by["Without Colour"][0], r"^#[0-9a-f]{6}$")

    def test_eval_case(self):
        cases = [{"nr": 1, "typ": "farbe", "kurs": "With Colour", "farbe": "#91349B", "frage": "?", "antwort": "!"},
                 {"nr": 2, "typ": "farbe", "kurs": "Without Colour", "farbe": "#000000", "frage": "?", "antwort": "!"}]
        write_json(self.st.system(evalmod.DATEI), {"faelle": cases})
        self.assertEqual([e["ok"] for e in evalmod.run(self.st.root)["ergebnisse"]], [True, False])


class TestOnTheDarkPage(unittest.TestCase):
    """Canvas colours are often very dark; on the dark page they are lightened – same hue, never invisible."""

    def test_colours_stay_visible_and_keep_their_hue(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        body = (Path(__file__).resolve().parent.parent / "syllaai" / "assets" / "_body.html").read_text(encoding="utf-8")
        self.assertTrue("/*KC:START*/" in body, "colour helper not found in the page")
        js = body.split("/*KC:START*/", 1)[1].split("/*KC:END*/", 1)[0]
        cols = ["#91349B", "#0076B8", "#4D3D4D", "#324A4D", "#D41E00", "#008400", "#986C16", "#000000", "#ffffff", "nonsense", ""]
        r = subprocess.run([node, "-e", js + "\nconsole.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0,'utf8')).map(c=>{const o=KC.show(c);"
                            "return o?{o,a:KC.hsl(...KC.rgb(c)),b:KC.hsl(...KC.rgb(o))}:null})))"],
                           input=json.dumps(cols), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-600:])
        out = json.loads(r.stdout)
        self.assertEqual(out[-2:], [None, None])                                         # not a colour -> nothing, never a style
        shown = [x for x in out if x]
        self.assertEqual(len(shown), 9)
        for x in shown:
            self.assertRegex(x["o"], r"^#[0-9a-f]{6}$")
            self.assertGreaterEqual(x["b"][2], 0.57)                                     # light enough on #09090b
            if x["a"][1] > 0.15 and 0.05 < x["a"][2] < 0.95:                             # a real colour keeps its hue
                d = abs(x["a"][0] - x["b"][0])
                self.assertLess(min(d, 360 - d), 4)
        self.assertEqual(len({x["o"] for x in shown[:7]}), 7)                            # seven courses, seven different dots


if __name__ == "__main__":
    unittest.main(verbosity=2)
