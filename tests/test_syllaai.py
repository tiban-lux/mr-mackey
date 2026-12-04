"""SyllaAI – automated tests (no Canvas, no Claude usage: Claude is replaced by a fake).

Run:  python -m unittest discover -s tests -v      (inside the syllaai/ folder)
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import ki, lernen, briefing, storage, config as cfgmod  # noqa: E402
from syllaai.storage import Store, read_json, write_json, write_md  # noqa: E402


def make_store(tmp: Path) -> Store:
    """Minimal data folder like after the first Canvas run: one course + student guide."""
    st = Store(tmp / "SyllaAI")
    st.init("de")
    write_json(st.system("settings.json"), {"language": "de", "layer2": {"university": "LSB", "programme": "BiB", "year": 3},
                                            "technik": {"canvas_url": "https://x.instructure.com", "chrome": False},
                                            "releases": {"attendance": False}, "channels": ["whatsapp"],
                                            "briefing": {"morning_free_day": "09:00"}})
    cdir = st.course_dir("Test Course")
    write_md(cdir / "syllabus.md", {"schicht": 3}, "# Syllabus\nMidterm 40 %, Final 60 %.")
    write_md(cdir / "dateien" / "2026-09-20_Session 1.md", {"canvas_id": 1, "typ": "pdf"}, "# Session 1\n## Seite 1\n" + "The demand curve shows the quantity demanded at each price. " * 20)
    st.save_state({"courses": {"100": {"name": "Test Course", "info": False, "dir": st.rel(cdir)}}})
    write_json(st.raw("100", "assignment_groups.json"), [{"name": "Assignments", "group_weight": 20, "assignments": [
        {"id": 5, "name": "Essay", "due_at": (datetime.now() + timedelta(days=3)).isoformat(), "submission_types": ["online_upload"],
         "description": "<p>Write 500 words.</p>"}]}])
    write_json(st.raw("100", "events.json"), [])
    return st


PAIR = ["en", "de"]


def fake_answer(schema: dict) -> dict:
    if schema is ki.SCHEMA_REGELN:
        return {"gewichte_syllabus": {"Midterm": 40, "Final": 60}, "bestehensgrenzen": None, "anwesenheit": None,
                "pruefungen": [{"art": "Final", "datum": "2027-01-15", "format": "MC"}], "peer_review": None, "sonstiges": [], "quellen": ["x"]}
    if schema is ki.SCHEMA_HANDLUNGEN:
        return {"handlungen": [{"id": 5, "text": "500 Wörter schreiben + hochladen", "text_en": "Write 500 words + upload"}]}
    if schema is ki.SCHEMA_QUELLEN:
        return {"kurssprache": "en", "quellen": [{"datei": "2026-09-20_Session 1.md", "art": "vorlesung", "titel": "Session 1", "nummer": "1"}]}
    if schema is ki.SCHEMA_KAPITEL:
        return {"titel": PAIR, "kurz": [PAIR, PAIR, PAIR],
                "karten": [{"t": "open", "q": PAIR, "a": PAIR, "s": 1}, {"t": "tf", "q": PAIR, "a": PAIR, "c": True, "s": 1},
                           {"t": "mc", "q": PAIR, "a": PAIR, "o": [PAIR, PAIR], "c": 1, "s": 1}, {"t": "open", "q": PAIR, "a": PAIR, "s": 1}]}
    if schema is ki.SCHEMA_PROJEKTE:
        return {"projekte": []}
    raise AssertionError("unexpected schema")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.st = make_store(self.tmp)
        cfg_patch = mock.patch.object(cfgmod, "CONFIG_DIR", self.tmp / "_device")   # device_id never touches ~/.syllaai
        cfg_patch.start()
        self.addCleanup(cfg_patch.stop)
        self.calls = []

        def fake(prompt, schema, cwd, model=None, timeout=None, tools="Read", chrome=False, **kw):
            self.calls.append(schema)
            return fake_answer(schema), {"sekunden": 0}
        self.fake = fake

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_pipeline(self, fake=None):
        with mock.patch.object(ki, "call_claude", fake or self.fake), mock.patch.object(ki, "find_claude", lambda: "claude"):
            return ki.Pipeline(self.st, log=lambda *a: None).run(workers=1)


class TestValidate(unittest.TestCase):
    def test_types(self):
        s = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer"}}}
        self.assertEqual(ki.validate({"a": 1}, s), [])
        self.assertTrue(ki.validate({"a": True}, s))          # bool is not an integer
        self.assertTrue(ki.validate({}, s))                   # missing field

    def test_kapitel_check(self):
        bad = fake_answer(ki.SCHEMA_KAPITEL)
        bad["karten"][2]["c"] = 5                              # index out of range
        self.assertTrue(ki._check_kapitel(bad))
        self.assertEqual(ki._check_kapitel(fake_answer(ki.SCHEMA_KAPITEL)), [])

    def test_dates(self):
        self.assertTrue(ki._check_dates({"pruefungen": [{"datum": "18.01.2027"}]}))
        self.assertEqual(ki._check_dates({"pruefungen": [{"datum": "2027-01-18"}]}), [])


class TestSetupInput(unittest.TestCase):
    """Mac test 22.11.: 'icloud' became a relative data folder; 'en, de' became one language code."""

    def test_languages(self):
        from syllaai.setup_wizard import parse_languages
        self.assertEqual(parse_languages("en, de"), ["en", "de"])
        self.assertEqual(parse_languages("DE"), ["de"])
        self.assertEqual(parse_languages("de de/fr"), ["de", "fr"])
        self.assertEqual(parse_languages(""), ["en"])
        self.assertEqual(parse_languages("deutsch!"), ["en"])

    def test_channels_only_what_can_be_delivered(self):
        import io, contextlib
        from syllaai import setup_wizard as sw
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(sw.parse_channels("WhatsApp, mail, phone, teams"), ["whatsapp", "geraet"])
            self.assertIn("mail, teams", out.getvalue())
            self.assertEqual(sw.parse_channels("handy", True), ["geraet"])
            self.assertEqual(sw.parse_channels("kalender", True), ["geraet"])     # nothing usable → this computer
            self.assertEqual(sw.parse_channels(""), ["geraet"])
        for lang in ("de", "en"):
            self.assertNotIn("iCloud", sw.T[lang]["data_dir"])
            self.assertNotIn("teams", sw.T[lang]["channels"])

    def test_data_dir_must_be_full_path(self):
        from syllaai import setup_wizard as sw
        with self.assertRaises(ValueError):
            sw.ask_data_dir(sw.Asker("en", {"data_dir": "icloud"}, False), False)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sw.ask_data_dir(sw.Asker("en", {"data_dir": d}, False), False), Path(d))

    def test_data_dir_interactive_reasks_and_confirms_new_folder(self):
        from unittest import mock
        from syllaai import setup_wizard as sw
        with tempfile.TemporaryDirectory() as d:
            new = str(Path(d) / "neu")
            answers = iter(["icloud", new, "n", '"' + new + '"', ""])      # relative → again; new folder: no → again; yes
            with mock.patch("builtins.input", lambda *_: next(answers)), mock.patch("builtins.print"):
                self.assertEqual(sw.ask_data_dir(sw.Asker("en", {}, True), False), Path(new))

    @unittest.skipIf(os.name == "nt", "escaped spaces only in POSIX shells")
    def test_dragged_mac_path(self):
        from syllaai.setup_wizard import clean_path_input
        self.assertEqual(clean_path_input("/Users/t/Library/Mobile\\ Documents/x "), "/Users/t/Library/Mobile Documents/x")


class TestMacNachrichten(unittest.TestCase):
    """MAC_AN_PC.md 22.11.: calendar duplicates, .md conflict copies, unchanged writes, self-update."""

    def test_md_conflicts_only_for_own_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "4_student").mkdir()
            (root / "4_student" / "ableitungen 2.md").write_text("neu", encoding="utf-8")       # original missing
            kurs = root / "3_kurse" / "CT" / "dateien"
            kurs.mkdir(parents=True)
            real = kurs / "2026-10-04_Sessions 1 & 2.md"
            real.write_text("echte Datei", encoding="utf-8")
            ann = root / "ankuendigungen"
            ann.mkdir()
            (ann / "Tournament - August 2.md").write_text("echt", encoding="utf-8")
            storage.heal_conflicts(root)
            self.assertEqual((root / "4_student" / "ableitungen.md").read_text(encoding="utf-8"), "neu")
            self.assertTrue(real.exists())
            self.assertTrue((ann / "Tournament - August 2.md").exists())
            self.assertFalse((ann / "Tournament - August.md").exists())

    def test_unchanged_write_does_not_touch_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lage.json"
            write_json(p, {"a": 1})
            os.utime(p, (1_000_000, 1_000_000))
            write_json(p, {"a": 1})
            self.assertEqual(int(p.stat().st_mtime), 1_000_000)
            write_json(p, {"a": 2})
            self.assertNotEqual(int(p.stat().st_mtime), 1_000_000)

    def test_calendar_adopts_existing_events(self):
        from syllaai import kalender_sync
        with tempfile.TemporaryDirectory() as d:
            st = Store(Path(d))
            st.init("de")
            day = (date.today() + timedelta(days=20)).isoformat()
            write_json(st.system("lage.json"), {"exams": [{"course_id": 1, "course": "MF", "art": "Final", "datum": day}]})
            posts = []

            class CV:
                base = "x/"
                s = mock.Mock()

                def get(self, *a):
                    return {"id": 7}

                def get_all(self, url, params=None):
                    return [{"id": 99, "title": "📝 MF: Final", "all_day_date": day, "start_at": day + "T00:00:00Z"}]
            CV.s.post = lambda *a, **k: posts.append(a)
            rep = kalender_sync.run(st, CV(), log=lambda *a: None)       # kalender_sync.json missing (lost in iCloud)
            self.assertEqual(rep["neu"], 0)
            self.assertEqual(rep.get("uebernommen"), 1)
            self.assertEqual(posts, [])
            self.assertEqual(read_json(st.system("kalender_sync.json"), {})["1:Final"]["id"], 99)

    def test_self_update_from_zip(self):
        import zipfile
        from syllaai import selbst_update
        with tempfile.TemporaryDirectory() as d:
            code = Path(d) / "code" / "syllaai"
            code.mkdir(parents=True)
            (code / "__main__.py").write_text("V = 'alt'\n", encoding="utf-8")
            (code / "app.py").write_text("V = 'alt'\n", encoding="utf-8")
            (code.parent / "requirements.txt").write_text("requests\n", encoding="utf-8")
            data = Path(d) / "_Privat" / "SyllaAI"
            data.mkdir(parents=True)
            zp = Path(d) / "_Privat" / "SyllaAI-Paket" / "SyllaAI.zip"
            zp.parent.mkdir()
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("SyllaAI/requirements.txt", "requests\n")
                z.writestr("SyllaAI/syllaai/__init__.py", '__version__ = "9.9.9"\n')
                z.writestr("SyllaAI/syllaai/__main__.py", "V = 'neu'\n")
                z.writestr("SyllaAI/syllaai/app.py", "V = 'neu'\n")
                z.writestr("SyllaAI/syllaai/assets/x.html", "<p>")
            cfg = mock.Mock(extra={}, data_dir=str(data))
            self.assertTrue(selbst_update.check_and_install(cfg, base=code, log=lambda *a: None))
            self.assertEqual((code / "app.py").read_text(encoding="utf-8"), "V = 'neu'\n")
            self.assertTrue((code / "assets" / "x.html").exists())
            self.assertFalse(selbst_update.check_and_install(cfg, base=code, log=lambda *a: None))   # same -> nothing


class TestGitHubUpdate(unittest.TestCase):
    """Issue #7: devices without a cloud package update from the latest GitHub release – verified, checked, or not at all."""

    def setUp(self):
        import hashlib, io, zipfile
        from syllaai import selbst_update
        self.su = selbst_update
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.code = d / "code" / "syllaai"
        self.code.mkdir(parents=True)
        for n, c in (("__init__.py", '__version__ = "0.3.0"\n'), ("__main__.py", "V = 'alt'\n"), ("app.py", "V = 'alt'\n")):
            (self.code / n).write_text(c, encoding="utf-8")
        (self.code.parent / "requirements.txt").write_text("requests\n", encoding="utf-8")
        (d / "data").mkdir()
        self.cfg = mock.Mock(extra={}, data_dir=str(d / "data"))        # no SyllaAI-Paket next to the data folder
        self.cache = d / "update"
        self.calls = []

        def pack(app_src):
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr("SyllaAI/requirements.txt", "requests\n")
                z.writestr("SyllaAI/syllaai/__init__.py", '__version__ = "0.4.0"\n')
                z.writestr("SyllaAI/syllaai/__main__.py", "V = 'neu'\n")
                z.writestr("SyllaAI/syllaai/app.py", app_src)
            return b.getvalue()
        self.pack = pack
        self.sha = lambda data: hashlib.sha256(data).hexdigest()

    def get(self, tag, data, sha):
        def fake(url, **kw):
            self.calls.append(url)
            if url.endswith("/releases/latest"):
                return mock.Mock(status_code=200, json=lambda: {"tag_name": tag, "assets": [
                    {"name": "SyllaAI.zip", "browser_download_url": "https://x/SyllaAI.zip"},
                    {"name": "SyllaAI.zip.sha256", "browser_download_url": "https://x/SyllaAI.zip.sha256"}]})
            if url.endswith(".sha256"):
                return mock.Mock(status_code=200, text=sha + "  SyllaAI.zip\n")
            return mock.Mock(status_code=200, content=data)
        return fake

    def install(self, tag, data, sha, **kw):
        logs = []
        ok = self.su.check_and_install(self.cfg, base=self.code, log=logs.append, force=True, cache=self.cache,
                                       get=self.get(tag, data, sha), **kw)
        return ok, " ".join(logs)

    def test_newer_release_is_installed(self):
        data = self.pack("V = 'neu'\n")
        ok, _ = self.install("v0.4.0", data, self.sha(data))
        self.assertTrue(ok)
        self.assertEqual(self.su.installed_version(self.code), "0.4.0")
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = 'neu'\n")

    def test_same_or_older_release_downloads_nothing(self):
        data = self.pack("V = 'neu'\n")
        for tag in ("v0.3.0", "v0.2.9", "nightly"):
            self.calls.clear()
            ok, _ = self.install(tag, data, self.sha(data))
            self.assertFalse(ok)
            self.assertEqual(len(self.calls), 1, tag)                  # only the release lookup
        self.assertEqual(self.su.installed_version(self.code), "0.3.0")

    def test_wrong_checksum_is_not_installed(self):
        data = self.pack("V = 'neu'\n")
        ok, log = self.install("v0.4.0", data, "0" * 64)
        self.assertFalse(ok)
        self.assertIn("Prüfsumme", log)
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = 'alt'\n")

    def test_broken_release_keeps_the_running_version(self):
        data = self.pack("def kaputt(:\n")                             # does not even compile
        ok, log = self.install("v0.4.0", data, self.sha(data))
        self.assertFalse(ok)
        self.assertIn("alte Version bleibt", log)
        self.assertEqual(self.su.installed_version(self.code), "0.3.0")
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = 'alt'\n")
        self.assertFalse(self.code.with_name("syllaai.neu").exists())

    def test_offline_and_switch_off(self):
        def offline(url, **kw):
            raise OSError("no network")
        self.assertFalse(self.su.check_and_install(self.cfg, base=self.code, log=lambda *a: None, force=True,
                                                   cache=self.cache, get=offline))
        self.cfg.extra = {"update_quelle": "aus"}
        data = self.pack("V = 'neu'\n")
        ok, _ = self.install("v0.4.0", data, self.sha(data))
        self.assertFalse(ok)
        self.assertEqual(self.calls, [])

    def test_github_is_asked_at_most_every_six_hours(self):
        data = self.pack("V = 'neu'\n")
        get = self.get("v0.3.0", data, self.sha(data))
        self.su._gh["next"] = 0.0
        for _ in range(3):
            self.su.check_and_install(self.cfg, base=self.code, log=lambda *a: None, cache=self.cache, get=get)
        self.assertEqual(len(self.calls), 1)
        self.su._gh["next"] = 0.0


class TestStorage(unittest.TestCase):
    def test_atomic_roundtrip_and_no_tmp_left(self):
        d = Path(tempfile.mkdtemp())
        try:
            write_json(d / "a.json", {"ä": 1})
            write_json(d / "a.json", {"ä": 2})
            self.assertEqual(read_json(d / "a.json"), {"ä": 2})
            self.assertEqual([p.name for p in d.iterdir()], ["a.json"])
        finally:
            shutil.rmtree(d)

    def test_resolve_paths_from_other_device(self):
        st = Store(Path(tempfile.gettempdir()) / "X" / "SyllaAI")
        self.assertEqual(st.resolve("3_kurse/A"), st.root / "3_kurse" / "A")
        self.assertEqual(st.resolve(r"C:\Users\x\iCloudDrive\LSB\_Privat\SyllaAI\3_kurse\Micro"), st.root / "3_kurse" / "Micro")
        self.assertEqual(st.resolve("/Users/y/Library/Mobile Documents/SyllaAI/2_hochschule/LSB/student_guide"),
                         st.root / "2_hochschule" / "LSB" / "student_guide")

    def test_academic_year(self):
        self.assertEqual(storage.academic_year(date(2026, 11, 22)), ("2026-08-01", "2027-08-31"))
        self.assertEqual(storage.academic_year(date(2027, 3, 1)), ("2026-08-01", "2027-08-31"))


class TestPipeline(Base):
    def test_first_run_then_nothing_to_do(self):
        rep = self.run_pipeline()
        self.assertEqual(rep["fehler"], 0, rep)
        self.assertIn("100", read_json(self.st.system("kursregeln.json")))
        self.assertEqual(read_json(self.st.system("handlungen.json"))["5"]["de"], "500 Wörter schreiben + hochladen")
        ls = lernen.load_all(self.st)[100]
        self.assertEqual(len(ls["kapitel"]), 1)
        self.assertEqual(len(ls["kapitel"][0]["karten"]), 4)
        n = len(self.calls)
        rep2 = self.run_pipeline()                       # unchanged inputs -> no Claude calls
        self.assertEqual(rep2["geplant"], 0)
        self.assertEqual(len(self.calls), n)

    def test_changed_syllabus_only_reruns_rules(self):
        self.run_pipeline()
        self.calls.clear()
        write_md(self.st.course_dir("Test Course") / "syllabus.md", {"schicht": 3}, "# Syllabus\nMidterm 50 %, Final 50 %.")
        self.run_pipeline()
        self.assertEqual(self.calls, [ki.SCHEMA_REGELN])

    def test_invalid_answer_never_overwrites_good_data(self):
        self.run_pipeline()
        good = read_json(self.st.system("kursregeln.json"))
        write_md(self.st.course_dir("Test Course") / "syllabus.md", {"schicht": 3}, "# changed")

        def bad(prompt, schema, *a, **k):
            return {"gewichte_syllabus": "kaputt"}, {}
        rep = self.run_pipeline(bad)
        self.assertEqual(rep["fehler"], 1)
        self.assertEqual(read_json(self.st.system("kursregeln.json")), good)
        self.assertFalse(read_json(self.st.system("ki_state.json"))["kursregeln:100"]["ok"])
        self.assertTrue(self.st.system("ki_log.jsonl").exists())

    def test_usage_limit_stops_run(self):
        def limit(*a, **k):
            raise ki.KIError("limit", "usage limit")
        rep = self.run_pipeline(limit)
        self.assertEqual(rep["abgebrochen"], "limit")
        self.assertEqual(rep["fehler"], 1)               # stops after the first failing task

    def test_overloaded_is_retried(self):
        n = {"i": 0}

        def flaky(prompt, schema, *a, **k):
            n["i"] += 1
            if n["i"] == 1:
                raise ki.KIError("ueberlastet", "overloaded")
            return fake_answer(schema), {}
        with mock.patch.object(ki.time, "sleep", lambda s: None):
            rep = self.run_pipeline(flaky)
        self.assertEqual(rep["fehler"], 0, rep)

    def test_handmade_data_is_adopted_not_overwritten(self):
        write_json(self.st.system("kursregeln.json"), {"100": {"handgemacht": True}})
        self.run_pipeline()
        self.assertNotIn(ki.SCHEMA_REGELN, self.calls)
        self.assertEqual(read_json(self.st.system("kursregeln.json"))["100"], {"handgemacht": True})

    def test_manual_lernstoff_kept_and_progress_ids_stable(self):
        lern = self.st.course_dir("Test Course") / "lernen" / "lernstoff.json"
        write_json(lern, {"course_id": 100, "kurs": "Test Course", "sprachen": ["en", "de"], "kapitel": [
            {"id": "ch01", "kapitel": 1, "datei": "2026-09-20_Session 1.md", "titel": PAIR, "kurz": [PAIR],
             "karten": [{"t": "open", "q": PAIR, "a": PAIR, "s": 1}]}]})
        self.run_pipeline()
        ls = lernen.load_all(self.st)[100]
        self.assertEqual([c["id"] for c in ls["kapitel"]], ["ch01"])     # same file -> no duplicate chapter
        self.assertNotIn(ki.SCHEMA_KAPITEL, self.calls)


class TestLock(Base):
    def test_lock_and_device_handover(self):
        from syllaai import __main__ as m
        write_json(self.st.system("lock.json"), {"geraet": "anderes", "pid": 1, "was": "run", "seit": datetime.now().isoformat()})
        self.assertFalse(m.acquire_lock(self.st, "run"))
        write_json(self.st.system("lock.json"), {"geraet": "anderes", "pid": 1, "was": "run",
                                                 "seit": (datetime.now() - timedelta(hours=5)).isoformat()})
        self.assertTrue(m.acquire_lock(self.st, "run"))                    # stale lock is taken over
        m.release_lock(self.st)
        self.assertFalse(self.st.system("lock.json").exists())

    def test_dashboard_script_parses(self):
        """The whole page is one script: one syntax error (e.g. a name declared twice) = blank page. Checked with node."""
        import shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        body = (Path(__file__).resolve().parent.parent / "syllaai" / "assets" / "_body.html").read_text(encoding="utf-8")
        js = body.split("<script>", 1)[1].rsplit("</script>", 1)[0]
        for k in ("LAGE", "LERN", "PROJ", "EIGEN"):
            js = js.replace(f"/*__{k}_JSON__*/", "{}")
        r = subprocess.run([node, "-e", "new Function(require('fs').readFileSync(0,'utf8'))"], input=js,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])

    def test_claude_pointer_install_and_uninstall_roundtrip(self):
        from unittest import mock
        from syllaai import setup_wizard, deinstall
        home = Path(tempfile.mkdtemp())
        (home / ".claude").mkdir()
        orig_md = "# Meine Regeln\n- etwas Eigenes\n"
        orig_set = {"model": "opus", "permissions": {"allow": ["Bash(git:*)"], "additionalDirectories": ["C:/x"]}}
        (home / ".claude" / "CLAUDE.md").write_text(orig_md, encoding="utf-8")
        (home / ".claude" / "settings.json").write_text(json.dumps(orig_set), encoding="utf-8")
        data = home / "SyllaAI"
        with mock.patch("pathlib.Path.home", return_value=home):
            setup_wizard.install_claude_pointer(data, "en")
            setup_wizard.install_claude_pointer(data, "en")                      # idempotent
            md = (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertEqual(md.count("SYLLAAI:START"), 1)
            self.assertIn(str(data), json.loads((home / ".claude" / "settings.json").read_text())["permissions"]["additionalDirectories"])
            deinstall._claude_pointer_remove(str(data))
        self.assertEqual((home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8").strip(), orig_md.strip())
        self.assertEqual(json.loads((home / ".claude" / "settings.json").read_text()), orig_set)

    def test_heal_cloud_conflicts(self):
        from syllaai.storage import heal_conflicts
        sysd = self.st.root / "_system"; stud = self.st.root / "4_student"
        sysd.mkdir(exist_ok=True); stud.mkdir(exist_ok=True)
        write_json(sysd / "state 2.json", {"x": 1})                                   # original gone -> restored
        write_json(stud / "erledigt.json", {"a": {"status": "erledigt", "zeit": "2026-11-20T10:00"}, "b": {"status": "erledigt", "zeit": "2026-11-20T10:00"}})
        write_json(stud / "erledigt 2.json", {"a": {"status": "verworfen", "zeit": "2026-11-21T10:00"}, "c": {"status": "erledigt", "zeit": "2026-11-21T09:00"}})
        (self.st.root / "3_kurse").mkdir(exist_ok=True)
        (self.st.root / "3_kurse" / "Sessions 1 & 2.md").write_text("echt")          # legit name, untouched
        out = heal_conflicts(self.st.root)
        self.assertEqual(read_json(sysd / "state.json"), {"x": 1})
        e = read_json(stud / "erledigt.json")
        self.assertEqual(set(e), {"a", "b", "c"})                                      # nothing lost
        self.assertEqual(e["a"]["status"], "verworfen")                                # newer wins per entry
        self.assertFalse((stud / "erledigt 2.json").exists())
        self.assertTrue((self.st.root / "3_kurse" / "Sessions 1 & 2.md").exists())
        self.assertEqual(len(out), 2)

    def test_damaged_json_does_not_crash(self):
        p = self.st.root / "_system" / "kaputt.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text('{"halb": ', encoding="utf-8")
        self.assertEqual(read_json(p, {"d": 1}), {"d": 1})
        self.assertTrue(any(x.name.startswith("kaputt.json.kaputt-") for x in p.parent.iterdir()))

    def test_same_device_other_process_is_blocked(self):
        from syllaai import __main__ as m
        import subprocess
        alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            write_json(self.st.system("lock.json"), {"geraet": m.device_name(), "pid": alive.pid, "was": "run", "seit": datetime.now().isoformat()})
            self.assertTrue(m.pid_alive(alive.pid))
            self.assertFalse(m.acquire_lock(self.st, "run"))           # hourly run vs. refresh button on the same PC
        finally:
            alive.kill(); alive.wait()
        self.assertFalse(m.pid_alive(alive.pid))
        self.assertTrue(m.acquire_lock(self.st, "run"))                # killed run -> lock taken over, no 90-min block
        write_json(self.st.system("lock.json"), {"geraet": m.device_name(), "pid": os.getpid(), "was": "run", "seit": datetime.now().isoformat()})
        self.assertTrue(m.acquire_lock(self.st, "run"))                # own lock: fine

    def test_skip_when_other_device_ran_recently(self):
        from syllaai import __main__ as m
        write_json(self.st.system("letzter_lauf.json"), {"ok": True, "geraet": "anderes", "ende": datetime.now().isoformat(timespec="seconds")})
        cfg = mock.Mock(extra={"rolle": "auto"})
        rep = m.full_run(cfg, self.st, log=lambda *a: None)
        self.assertIn("uebersprungen", rep)
        self.assertEqual(read_json(self.st.system("letzter_lauf.json"))["geraet"], "anderes")   # not overwritten


class TestOfflineRun(Base):
    """Issue #2: a run without network must not replace the last good run nor block other devices."""

    def test_network_error_keeps_last_good_run(self):
        import requests
        from syllaai import __main__ as m, token_renew, crawl
        good = {"ok": True, "geraet": "anderes", "geraet_id": "x", "ende": "2026-11-23T12:40:00"}
        write_json(self.st.system("letzter_lauf.json"), good)
        cfg = mock.Mock(extra={"rolle": "auto"}, canvas_url="https://x.instructure.com")
        err = requests.exceptions.ConnectionError("NameResolutionError: lsb.instructure.com")
        with mock.patch.object(token_renew, "renew_if_needed", return_value={}), \
                mock.patch.object(crawl, "run", side_effect=err):
            rep = m.full_run(cfg, self.st, log=lambda *a: None, force=True)
        self.assertTrue(rep.get("offline"), rep)
        self.assertEqual(read_json(self.st.system("letzter_lauf.json")), good)          # last good run untouched
        self.assertTrue(read_json(self.st.system("offline_versuch.json"))["offline"])  # attempt still visible
        self.assertFalse(self.st.system("lock.json").exists() and read_json(self.st.system("lock.json")))

    def test_app_retries_offline_run_after_10_minutes(self):
        from syllaai import selbst_update as su
        t = datetime(2026, 11, 23, 13, 36)
        self.assertTrue(su.should_run(t, done=None, retry_at=None))
        self.assertFalse(su.should_run(t, done="2026-11-23 13", retry_at=None))              # this hour already ran
        self.assertFalse(su.should_run(t, done=None, retry_at=t + timedelta(minutes=10)))
        self.assertTrue(su.should_run(t + timedelta(minutes=10), done=None, retry_at=t + timedelta(minutes=10)))
        self.assertTrue(su.should_run(datetime(2026, 11, 23, 14, 5), done=None, retry_at=datetime(2026, 11, 23, 14, 0)))  # retry also before :35
        self.assertFalse(su.should_run(datetime(2026, 11, 23, 23, 40), done=None, retry_at=None))  # night

class TestBriefing(Base):
    def lage(self, sessions):
        write_json(self.st.system("lage.json"), {"courses": [{"id": 100, "name": "Test Course", "sessions": sessions,
                                                              "absence_status": "ok", "absence_pct": 0}],
                                                 "tasks": [{"id": 5, "course": "Test Course", "action": "Essay schreiben",
                                                            "due": (datetime.now() + timedelta(days=2)).astimezone().isoformat(), "missing": False}],
                                                 "exams": []})

    def test_due_window(self):
        tz = timezone(timedelta(hours=1))
        self.lage([{"start": "2026-11-23T11:15:00+01:00", "optional": False}])
        self.assertFalse(briefing.due_now(self.st, datetime(2026, 11, 23, 9, 5, tzinfo=tz)))
        self.assertTrue(briefing.due_now(self.st, datetime(2026, 11, 23, 10, 5, tzinfo=tz)))
        self.assertTrue(briefing.due_now(self.st, datetime(2026, 11, 23, 15, 5, tzinfo=tz)))    # late briefing (devices were off)
        self.assertFalse(briefing.due_now(self.st, datetime(2026, 11, 23, 18, 5, tzinfo=tz)))   # too late – skip the day
        self.assertFalse(briefing.is_late(self.st, datetime(2026, 11, 23, 10, 5, tzinfo=tz)))
        self.assertTrue(briefing.is_late(self.st, datetime(2026, 11, 23, 15, 5, tzinfo=tz)))

    def test_done_tasks_are_skipped_and_sent_once(self):
        self.lage([])
        self.assertIn("Essay schreiben", briefing.build(self.st)["text"])
        write_json(self.st.student("erledigt.json"), {"task:5": {"status": "erledigt"}})
        self.assertNotIn("Essay schreiben", briefing.build(self.st)["text"])
        briefing.mark_sent(self.st, "test")
        now = datetime.now().astimezone().replace(hour=9, minute=5)
        self.assertFalse(briefing.due_now(self.st, now))                   # already sent today


class TestLernen(Base):
    def test_leitner(self):
        r = lernen.answer(self.st, "100:x-0", True, today=date(2026, 11, 22))
        self.assertEqual((r["box"], r["faellig"]), (2, "2026-11-24"))
        r = lernen.answer(self.st, "100:x-0", False, today=date(2026, 11, 22))
        self.assertEqual((r["box"], r["faellig"]), (1, "2026-11-22"))
        self.assertTrue(self.st.student("lernprofil.md").exists())


class TestNotifications(Base):
    def setUp(self):
        super().setUp()
        self.now = datetime.now().astimezone().replace(hour=14, minute=5, second=0, microsecond=0)
        write_json(self.st.system("lage.json"), {"courses": [{"id": 100, "name": "Test Course", "sessions": [], "absence_status": "ok"}],
            "tasks": [{"id": 7, "course": "Test Course", "action": "Abgabe hochladen", "missing": False,
                       "due": (self.now + timedelta(hours=3)).isoformat()}], "exams": []})
        self.sent = []
        self.p = mock.patch.object(briefing, "deliver_whatsapp", lambda st, text: (self.sent.append(text), {"ok": True})[1])
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_urgent_once(self):
        briefing.run_notifications(self.st, log=lambda *a: None, now=self.now)
        briefing.run_notifications(self.st, log=lambda *a: None, now=self.now + timedelta(hours=1))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Abgabe hochladen", self.sent[0])

    def test_done_task_not_notified(self):
        write_json(self.st.student("erledigt.json"), {"task:7": {"status": "erledigt"}})
        briefing.run_notifications(self.st, log=lambda *a: None, now=self.now)
        self.assertEqual(self.sent, [])

    def test_evening_only_if_critical_and_keeps_today(self):
        write_json(self.st.system("briefing.json"), {"datum": self.now.date().isoformat(), "gesendet": {"kanal": "x"}})
        eve = self.now.replace(hour=20, minute=5)
        write_json(self.st.student("erledigt.json"), {"task:7": {"status": "erledigt"}})
        briefing.run_notifications(self.st, log=lambda *a: None, now=eve)
        self.assertEqual(self.sent, [])                                  # nothing critical tomorrow
        self.assertEqual(read_json(self.st.system("briefing.json"))["gesendet"], {"kanal": "x"})   # untouched


class TestProjects(Base):
    def test_existing_pipeline_project_kept(self):
        write_json(self.st.system("projekte.json"), {"projekte": [{"id": "c100-5", "course_id": 100, "task_id": 5, "pipeline": True,
                                                                     "titel": "Alt", "schritte": [{"id": "s1", "text": "A"}]}]})
        ag = read_json(self.st.raw("100", "assignment_groups.json"))
        ag[0]["assignments"][0]["name"] = "Group Project"
        write_json(self.st.raw("100", "assignment_groups.json"), ag)
        p = ki.Pipeline(self.st, log=lambda *a: None)
        t = next(x for x in p.tasks() if x.key == "projekte")
        t.apply({"projekte": [{"course_id": 100, "task_id": 5, "titel": "Neu", "art": "x", "frist": "2026-12-01", "anteil": "?",
                               "thema": None, "team": [], "anforderungen": [], "unbekannt": [], "quelle": "q", "termine": [],
                               "schritte": [{"text": "B"}, {"text": "C"}]}]})
        pr = read_json(self.st.system("projekte.json"))["projekte"]
        self.assertEqual(len(pr), 1)
        self.assertEqual(pr[0]["schritte"], [{"id": "s1", "text": "A"}])      # ✓ keys stay valid


class TestThinFiles(Base):
    def test_no_cards_from_almost_empty_file(self):
        write_md(self.st.course_dir("Test Course") / "dateien" / "2026-09-20_Session 1.md", {"canvas_id": 1}, "# Session 1\n## Seite 1\nSlides 5 & 6")
        self.run_pipeline()
        self.assertNotIn(ki.SCHEMA_KAPITEL, self.calls)


class TestDeviceIdentity(Base):
    """Issue #3: the hostname changes with the network (…fritz.box ↔ ….local) – ownership must not."""

    def setUp(self):
        super().setUp()
        from syllaai import __main__ as m
        self.m = m

    def test_device_id_is_stable_and_local(self):
        a, b = self.m.device_id(), self.m.device_id()
        self.assertEqual(a, b)
        self.assertEqual((self.tmp / "_device" / "device_id").read_text().strip(), a)

    def test_lock_released_after_hostname_change(self):
        with mock.patch.object(self.m, "device_name", lambda: "MyMacBook.fritz.box"):
            self.assertTrue(self.m.acquire_lock(self.st, "run"))
        with mock.patch.object(self.m, "device_name", lambda: "My-MacBook.local"):
            self.m.release_lock(self.st)                          # 24.11.: this left the lock behind for 90 min
        self.assertFalse(self.st.system("lock.json").exists())

    def test_other_device_with_same_hostname_is_not_us(self):
        write_json(self.st.system("lock.json"), {"geraet": self.m.device_name(), "geraet_id": "other-device",
                                                 "pid": os.getpid(), "was": "run", "seit": datetime.now().isoformat()})
        self.assertFalse(self.m.acquire_lock(self.st, "run"))     # foreign lock stays respected
        self.m.release_lock(self.st)
        self.assertTrue(self.st.system("lock.json").exists())     # and is never released by us

    def test_legacy_lock_without_id_is_still_recognised(self):
        write_json(self.st.system("lock.json"), {"geraet": self.m.device_name(), "pid": os.getpid(),
                                                 "was": "run", "seit": datetime.now().isoformat()})
        self.m.release_lock(self.st)
        self.assertFalse(self.st.system("lock.json").exists())

    def test_recent_run_is_judged_by_id_not_hostname(self):
        mine = {"geraet": "whatever.local", "geraet_id": self.m.device_id()}
        theirs = {"geraet": self.m.device_name(), "geraet_id": "pc-1234"}
        self.assertTrue(self.m.is_this_device(mine))
        self.assertFalse(self.m.is_this_device(theirs))
        self.assertFalse(self.m.is_this_device(None))


class TestWhatsAppDelivery(Base):
    """Issues #1 + #12: paste from the clipboard, read back, never send a mismatch, restore the user's clipboard."""
    TEXT = "*SyllaAI · Di 24.11.*\n\n📅 *Heute*\n• 09:00 OB\n\n✅ *Zu tun*\n• MF: Podcast → Fr 27.11."

    def setUp(self):
        super().setUp()
        from syllaai import clipboard
        self.cb = clipboard
        self.board = ["USER-CLIPBOARD"]
        self.prompts = []
        for name, fn in {"available": lambda: True, "get_text": lambda: self.board[-1],
                         "set_text": lambda t: (self.board.append(t), True)[1],
                         "paste_key": lambda: "Cmd+V", "select_all_key": lambda: "Cmd+A"}.items():
            pt = mock.patch.object(clipboard, name, fn)
            pt.start()
            self.addCleanup(pt.stop)

    def claude(self, answer=None, exc=None):
        def fake(prompt, schema, cwd, **kw):
            self.prompts.append((prompt, kw))
            if exc:
                raise exc
            return answer, {"sekunden": 1}
        return mock.patch.object(ki, "call_claude", fake)

    def test_pastes_reads_back_and_restores_clipboard(self):
        with self.claude({"gesendet": True, "hinweis": "ok", "chat_titel": "Alex (du)", "feld_leer": True}):
            r = briefing.deliver_whatsapp(self.st, self.TEXT)
        self.assertTrue(r["ok"])
        self.assertEqual(self.board[1], self.TEXT)                       # briefing put on the clipboard
        self.assertEqual(self.board[-1], "USER-CLIPBOARD")               # user's clipboard restored
        prompt, kw = self.prompts[0]
        self.assertTrue(kw.get("chrome"))
        for must in ("Cmd+V", "NICHT per Skript", "GENAU EINMAL", "*SyllaAI · Di 24.11.*", "• MF: Podcast → Fr 27.11.",
                     "KEIN Enter", "Chat-Titel"):
            self.assertIn(must, prompt)

    def test_clipboard_failure_sends_nothing(self):
        with mock.patch.object(self.cb, "set_text", lambda t: False), self.claude({"gesendet": True, "hinweis": ""}):
            r = briefing.deliver_whatsapp(self.st, self.TEXT)
        self.assertFalse(r["ok"])
        self.assertEqual(self.prompts, [])                               # Chrome agent never started

    def test_agent_error_still_restores_clipboard(self):
        with self.claude(exc=ki.KIError("limit", "Limit erreicht")):
            r = briefing.deliver_whatsapp(self.st, self.TEXT)
        self.assertFalse(r["ok"])
        self.assertEqual(self.board[-1], "USER-CLIPBOARD")

    def test_mismatch_reported_by_agent_is_not_ok(self):
        with self.claude({"gesendet": False, "hinweis": "Text doppelt – Feld geleert", "feld_leer": True}):
            r = briefing.deliver_whatsapp(self.st, self.TEXT)
        self.assertFalse(r["ok"])
        self.assertTrue(r["feld_leer"])

    def test_two_browsers_prompt_takes_the_one_on_this_computer(self):
        with self.claude({"gesendet": True, "hinweis": "ok"}):
            briefing.deliver_whatsapp(self.st, self.TEXT)
        prompt = self.prompts[0][0]
        for must in ("mehrere Chrome-Browser", "DIESEM Computer", briefing._this_os(), "Nie einen anderen"):
            self.assertIn(must, prompt)

    def test_reason_why_not_sent(self):
        two = "Nichts gesendet. Es sind zwei Chrome-Browser verbunden, es ist keiner ausgewählt."
        with self.claude({"gesendet": False, "hinweis": two}):
            self.assertEqual(briefing.deliver_whatsapp(self.st, self.TEXT)["grund"], "browser")
        with self.claude({"gesendet": False, "hinweis": "QR-Code sichtbar, nicht angemeldet"}):
            self.assertEqual(briefing.deliver_whatsapp(self.st, self.TEXT)["grund"], "login")
        with self.claude({"gesendet": False, "hinweis": "Text doppelt – Feld geleert"}):
            self.assertEqual(briefing.deliver_whatsapp(self.st, self.TEXT)["grund"], "sonst")
        with self.claude({"gesendet": False, "hinweis": "x", "grund": "login"}):
            self.assertEqual(briefing.deliver_whatsapp(self.st, self.TEXT)["grund"], "login")
        with self.claude({"gesendet": True, "hinweis": "ok"}):
            self.assertIsNone(briefing.deliver_whatsapp(self.st, self.TEXT)["grund"])

    def test_dashboard_advice_follows_the_reason(self):
        from pathlib import Path
        body = (Path(briefing.__file__).parent / "assets" / "_body.html").read_text(encoding="utf-8")
        self.assertIn("wa.grund==='browser'?t().wa_browser", body)
        self.assertEqual(body.count("wa_browser:'"), 2)                   # de + en
        self.assertEqual(body.count("wa_other:'"), 2)

    def test_late_briefing_is_marked(self):
        tz = timezone(timedelta(hours=1))
        write_json(self.st.system("lage.json"), {"courses": [{"id": 1, "name": "X", "sessions": [
            {"start": "2026-11-24T09:00:00+01:00", "optional": False}]}], "tasks": [], "exams": []})
        sent = []
        late_now = datetime(2026, 11, 24, 14, 30, tzinfo=tz)
        with mock.patch.object(briefing, "datetime", wraps=datetime) as dt, \
                mock.patch.object(briefing, "deliver", lambda st, text, log=print: (sent.append(text), {"ok": True, "kanal": "test"})[1]), \
                mock.patch.object(briefing, "translate_if_needed", lambda st, t: t):
            dt.now.return_value = late_now
            briefing.run_if_due(self.st, log=lambda *a: None)
        self.assertEqual(len(sent), 1)
        self.assertIn("verspätet", sent[0].split("\n")[1])


class TestRenameMrMackey(Base):
    """Issue #6: user-facing name is Mr. Mackey; technical names stay (#9)."""

    def test_briefing_header(self):
        write_json(self.st.system("lage.json"), {"courses": [], "tasks": [], "exams": []})
        head = briefing.build(self.st, save=False)["text"].split("\n")[0]
        self.assertIn("Mr. Mackey", head)
        self.assertNotIn("SyllaAI", head)

    def test_no_visible_old_name_in_the_ui(self):
        import re
        assets = Path(__file__).resolve().parents[1] / "syllaai" / "assets"
        for f in ("_head.html", "_body.html"):
            text = (assets / f).read_text(encoding="utf-8")
            visible = re.sub(r"X-SyllaAI", "", text)            # security header name is technical, not shown
            self.assertNotIn("SyllaAI", visible, f)

    def test_uninstall_removes_only_our_desktop_links(self):
        from syllaai import deinstall
        desk = self.tmp / "Desktop"
        desk.mkdir()
        target = self.tmp / "SyllaAI.app"
        target.mkdir()
        try:
            (desk / "Mr. Mackey").symlink_to(target)
        except OSError:                                         # Windows without developer mode / admin rights
            self.skipTest("this account may not create symbolic links")
        (desk / "SyllaAI").mkdir()                             # a REAL folder of the user with the old name
        (desk / "SyllaAI" / "keep.txt").write_text("mine")
        done = deinstall.remove_desktop_links(desk)
        self.assertFalse((desk / "Mr. Mackey").exists() or (desk / "Mr. Mackey").is_symlink())
        self.assertTrue((desk / "SyllaAI" / "keep.txt").exists())   # never deleted
        self.assertTrue(target.exists())                         # link removed, not its target
        self.assertEqual(len(done), 1)


class TestAbgabeCheckTemplate(Base):
    """Issue #4: with a thin Canvas description, the course's own template/guideline file must reach the check."""

    def _setup(self, description: str):
        cdir = self.st.course_dir("Test Course")
        self.tpl = cdir / "dateien" / "2026-11-19_Personal Brochure class 1-9.md"
        write_md(self.tpl, {"canvas_id": 7}, "Results of the IAT do not need to be shared.")
        write_md(cdir / "dateien" / "2026-11-06_SLIDES_Class6-bias.md", {"canvas_id": 8}, "Bias slides")
        write_json(self.st.raw("100", "assignment_groups.json"), [{"name": "A", "assignments": [
            {"id": 9597, "name": "Personal Brochure - part 3", "description": description,
             "submission_types": ["online_text_entry"]}]}])
        draft = self.tmp / "draft.pdf"
        draft.write_text("x")
        seen = {}

        def fake_call(prompt, schema, cwd, **kw):
            seen["prompt"], seen["add_dirs"] = prompt, kw.get("add_dirs") or []
            return {"bereit": True, "erfuellt": [], "fehlt": [], "risiken": [], "fazit": "ok"}, {}
        from syllaai import abgabe_check, ordner
        with mock.patch.object(ordner, "safe_path", return_value=draft), mock.patch.object(ki, "call_claude", fake_call):
            res = abgabe_check.run(self.st, None, 9597, "draft.pdf")
        self.assertTrue(res["ok"], res)
        return seen

    def test_thin_description_passes_matching_template(self):
        seen = self._setup("<p>Classes 6, 7, 8</p>")
        self.assertIn(str(self.tpl), seen["prompt"])
        self.assertIn(self.tpl.parent, seen["add_dirs"])
        self.assertNotIn("SLIDES_Class6", seen["prompt"])          # only files that match the assignment name

    def test_full_description_needs_no_extra_files(self):
        seen = self._setup("<p>" + "Write about the classes and reflect on your own results. " * 20 + "</p>")
        self.assertNotIn(str(self.tpl), seen["prompt"])



class TestGradesInBriefing(Base):
    """Issue #18: a new grade appears once in the briefing (LSB 0–20 scale when Canvas shows 0 points)."""

    def setUp(self):
        super().setUp()
        write_json(self.st.system("lage.json"), {"courses": [{"id": 100, "name": "Test Course", "sessions": [],
                                                              "absence_status": "ok", "absence_pct": 0}], "tasks": [], "exams": []})
        write_json(self.st.raw("100", "feedback.json"), [
            {"aufgabe": "Mid-term", "aufgabe_id": 9553, "punkte": 14.75, "von": 0, "kommentare": []},
            {"aufgabe": "Quiz 1", "aufgabe_id": 9554, "punkte": 8, "von": 10, "kommentare": []},
            {"aufgabe": "Essay", "aufgabe_id": 5, "punkte": None, "von": 20, "kommentare": []},
            {"aufgabe": "Chapter 4", "aufgabe_id": 9555, "punkte": 0, "von": 0, "kommentare": []}])

    def test_new_grade_is_reported(self):
        write_json(self.st.system("briefing_stand.json"), {"noten": []})
        text = briefing.build(self.st, save=False)["text"]
        self.assertIn("Neue Noten", text)
        self.assertIn("Mid-term: 14,75 / 20 (Good)", text)
        self.assertIn("Quiz 1: 8 / 10", text)
        self.assertNotIn("Essay:", text)                      # not graded yet
        self.assertNotIn("Chapter 4", text)                   # 0 of 0 points = no real grade

    def test_known_grade_not_repeated(self):
        b = briefing.build(self.st, save=False)
        write_json(self.st.system("briefing_stand.json"), b["_stand"])
        self.assertNotIn("Neue Noten", briefing.build(self.st, save=False)["text"])

    def test_first_rollout_does_not_dump_old_grades(self):
        write_json(self.st.system("briefing_stand.json"), {"tasks": []})    # stand from before this feature
        self.assertNotIn("Neue Noten", briefing.build(self.st, save=False)["text"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
