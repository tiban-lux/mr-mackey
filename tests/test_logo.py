"""Logo + app icon (0.7.0) and the self-update on Windows (issue #1).

The logo is one drawing (syllaai/assets/logo.svg). The page shows it inline and colours its shirt with the accent
colour; icon.png / icon.ico are built from it by logo_bauen.py.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from syllaai import dashboard, selbst_update, symbole  # noqa: E402
from syllaai.storage import write_json  # noqa: E402
from test_syllaai import make_store  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "syllaai" / "assets"
HEMD = 'class="hemd" fill="#e0262f"'


class NoOwnLogo(unittest.TestCase):
    """The developer's own logo in ~/.syllaai must not leak into tests of the default logo."""

    def setUp(self):
        p = mock.patch.object(symbole, "custom", return_value=None)
        p.start()
        self.addCleanup(p.stop)


class TestLogo(NoOwnLogo):
    def test_drawing_has_exactly_one_shirt_in_the_default_accent(self):
        svg = (ASSETS / "logo.svg").read_text(encoding="utf-8")
        self.assertEqual(svg.count(HEMD), 1)          # the page's favicon() replaces exactly this colour
        self.assertNotIn("<script", svg.lower())
        self.assertNotIn("var(", svg)                 # plain attributes only: the icon renderer knows no CSS variables

    def test_page_shows_the_logo_and_ties_the_shirt_to_the_accent(self):
        with tempfile.TemporaryDirectory() as d:
            st = make_store(Path(d))
            write_json(st.system("lage.json"), {"courses": [], "tasks": [], "warnings": [], "exams": [], "language": "de"})
            html = dashboard.page(st)
        self.assertNotIn("<!--__LOGO__-->", html)
        brand = html.split('<div class="brand">', 1)[1].split("</div>", 1)[0]
        self.assertIn("<svg", brand)
        self.assertIn(HEMD, brand)
        self.assertIn(".brand .hemd{fill:var(--accent)", html)
        self.assertIn("favicon()", html)
        self.assertIn('rx="22%" fill="#131317"', html)       # tab icon: light glasses need the dark tile

    def test_waiting_page_shows_the_logo(self):
        with tempfile.TemporaryDirectory() as d:
            html = dashboard.page(make_store(Path(d)))            # no lage.json yet
        self.assertIn("preparing your data", html)
        self.assertIn(HEMD, html)
        self.assertIn("/favicon.ico", html)

    def test_icon_files_are_built_from_the_drawing(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        png = Image.open(ASSETS / "icon.png").convert("RGBA")
        self.assertEqual(png.size, (1024, 1024))
        self.assertEqual(png.getpixel((2, 2))[3], 0)              # rounded tile: the corner is transparent
        r, g, b, a = png.getpixel((512, 716))                     # the tie, default accent (scarlet)
        self.assertTrue(r > 180 and g < 90 and b < 90 and a == 255, (r, g, b, a))
        with Image.open(ASSETS / "icon.ico") as ico:
            sizes = set(ico.info["sizes"])
        self.assertTrue({(16, 16), (32, 32), (48, 48), (256, 256)} <= sizes, sizes)

    def test_app_serves_the_icon_files_to_this_computer_only(self):
        from http.server import ThreadingHTTPServer
        from syllaai import app
        with tempfile.TemporaryDirectory() as d:
            srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(make_store(Path(d))))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                for route, name in (("/favicon.ico", "icon.ico"), ("/icon.png", "icon.png"), ("/logo.svg", "logo.svg")):
                    with urllib.request.urlopen(base + route, timeout=5) as r:
                        self.assertEqual(r.read(), (ASSETS / name).read_bytes(), route)
            finally:
                srv.shutdown()
                srv.server_close()


class TestInstalledIcon(NoOwnLogo):
    def test_marker_decides_whether_the_icon_is_installed_again(self):
        with tempfile.TemporaryDirectory() as d:
            src, marker = Path(d) / "icon.png", Path(d) / "symbol.sha256"
            self.assertFalse(symbole.due(src, marker))            # no icon at all -> nothing to do
            src.write_bytes(b"neu")
            self.assertTrue(symbole.due(src, marker))             # never installed
            marker.write_text(symbole._sha(src), encoding="utf-8")
            self.assertFalse(symbole.due(src, marker))
            src.write_bytes(b"noch neuer")
            self.assertTrue(symbole.due(src, marker))             # the update brought a new icon

    def test_windows_shortcut_icon_follows_the_running_version(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            (cfg / "syllaai.ico").write_bytes(b"alt")
            with mock.patch.object(symbole, "ASSETS", ASSETS):
                self.assertTrue(symbole._windows(cfg))
                self.assertEqual((cfg / "syllaai.ico").read_bytes(), (ASSETS / "icon.ico").read_bytes())
                self.assertFalse(symbole._windows(cfg))           # same icon -> untouched

    def test_a_failure_never_stops_the_app(self):
        logs = []
        with mock.patch.object(symbole, "_windows", side_effect=OSError("x")), \
                mock.patch.object(symbole, "_mac", side_effect=OSError("x")):
            self.assertFalse(symbole.sync(log=logs.append, cfg_dir=Path(tempfile.gettempdir())))
        if sys.platform in ("win32", "darwin"):
            self.assertIn("nicht aktualisiert", " ".join(logs))


SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect class="hemd" fill="#00aa00" width="64" height="64"/></svg>'


class TestOwnLogo(unittest.TestCase):
    """A logo.svg / logo.png in the local config folder replaces logo and app icon on this device only."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg = Path(self._tmp.name)

    def test_default_without_a_file(self):
        self.assertIsNone(symbole.custom(self.cfg))
        self.assertIn(HEMD, symbole.markup(self.cfg))
        self.assertEqual(symbole.icon_file("icon.ico", self.cfg), ASSETS / "icon.ico")

    def test_own_svg_is_shown_and_keeps_the_accent_shirt(self):
        (self.cfg / "logo.svg").write_text('<?xml version="1.0"?>\n' + SVG, encoding="utf-8")
        m = symbole.markup(self.cfg)
        self.assertTrue(m.startswith("<svg"), m[:30])                 # XML header is not page markup
        self.assertIn('class="hemd" fill="#00aa00"', m)

    def test_own_svg_with_code_is_ignored(self):
        for bad in ('<svg onload="x()"></svg>', "<svg><script>x()</script></svg>", '<svg><a href="javascript:x()"/></svg>',
                    "<svg><foreignObject/></svg>", "no drawing"):
            (self.cfg / "logo.svg").write_text(bad, encoding="utf-8")
            self.assertIsNone(symbole.custom(self.cfg), bad)
            self.assertIn(HEMD, symbole.markup(self.cfg))

    def _figure(self, shirt=(60, 170, 40, 255)):
        """A head (skin colour) on a shirt, transparent around it."""
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rectangle([60, 150, 140, 199], fill=shirt)
        d.rectangle([94, 160, 106, 199], fill=(40, 40, 70, 255))          # tie
        d.ellipse([30, 10, 170, 160], fill=(243, 207, 171, 255))
        return im

    def test_own_png_without_a_shirt_stays_a_plain_image(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        Image.new("RGBA", (64, 64), (120, 120, 120, 255)).save(self.cfg / "logo.png")
        m = symbole.markup(self.cfg)
        self.assertTrue(m.startswith('<img alt="" src="data:image/png;base64,'), m[:60])
        self.assertNotIn("pngl", m)

    def test_own_png_gets_a_shirt_layer_for_the_accent_colour(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")
        self._figure().save(self.cfg / "logo.png")
        m = symbole.markup(self.cfg)
        self.assertTrue(m.startswith('<span class="pngl"><img alt="" src="data:image/png;base64,'), m[:60])
        self.assertIn('<i data-m="data:image/png;base64,', m)
        self.assertIn("mask-image:url(data:image/png;base64,", m)
        head = (ASSETS / "_head.html").read_text(encoding="utf-8")
        self.assertIn(".brand .pngl i{position:absolute;inset:0;background:var(--accent);mix-blend-mode:multiply", head)
        self.assertIn(".brand .pngl i", (ASSETS / "_body.html").read_text(encoding="utf-8"))      # tab icon follows too

    def test_shirt_takes_any_colour_and_the_rest_stays(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow not installed")
        im = self._figure()
        for colour, want in (("#e0262f", (224, 38, 47)), ("#3d6bff", (61, 107, 255)), ("#e8e8ec", (232, 232, 236))):
            out = symbole.recolour(im, colour)
            self.assertEqual(out.getpixel((70, 180))[:3], want, colour)                 # shirt
            self.assertEqual(out.getpixel((100, 80)), (243, 207, 171, 255), colour)     # face
            self.assertEqual(out.getpixel((100, 185)), (40, 40, 70, 255), colour)       # tie
            self.assertEqual(out.getpixel((5, 5))[3], 0, colour)                        # still transparent
        grey = self._figure(shirt=(120, 120, 120, 255))
        self.assertIsNone(symbole.shirt(grey))
        self.assertEqual(symbole.recolour(grey).tobytes(), grey.tobytes())

    def test_app_icon_of_an_own_png_wears_the_red_shirt(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        self._figure().save(self.cfg / "logo.png")
        with Image.open(symbole.icon_file("icon.png", self.cfg)) as im:
            r, g, b, a = im.convert("RGBA").getpixel((366, 1000 - 60))      # left of the tie
        self.assertTrue(r > 200 and g < 70 and b < 80 and a == 255, (r, g, b, a))

    def test_icon_is_built_from_the_own_logo_and_rebuilt_when_it_changes(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        (self.cfg / "logo.svg").write_text(SVG, encoding="utf-8")
        ico = symbole.icon_file("icon.ico", self.cfg)
        png = symbole.icon_file("icon.png", self.cfg)
        self.assertEqual((ico.parent, png.parent), (self.cfg, self.cfg))
        with Image.open(png) as im:
            r, g, b, a = im.convert("RGBA").getpixel((512, 900))
        self.assertTrue(g > 140 and r < 60 and b < 60, (r, g, b, a))
        first = png.read_bytes()
        self.assertEqual(symbole.icon_file("icon.png", self.cfg).read_bytes(), first)      # cached
        (self.cfg / "logo.svg").write_text(SVG.replace("#00aa00", "#0000cc"), encoding="utf-8")
        self.assertNotEqual(symbole.icon_file("icon.png", self.cfg).read_bytes(), first)
        (self.cfg / "syllaai.ico").write_bytes(b"alt")                                      # Windows shortcut icon follows
        self.assertTrue(symbole._windows(self.cfg))
        self.assertEqual((self.cfg / "syllaai.ico").read_bytes(), (self.cfg / "logo_icon.ico").read_bytes())
        (self.cfg / "logo.svg").unlink()                                                    # file removed -> default again
        self.assertTrue(symbole._windows(self.cfg))
        self.assertEqual((self.cfg / "syllaai.ico").read_bytes(), (ASSETS / "icon.ico").read_bytes())


class TestUpdateOnWindows(unittest.TestCase):
    """Issue #1: the same staged, checked update now also runs on Windows – where another process (the scheduled
    hourly run) may be busy and where a folder in use cannot be renamed."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.st = make_store(d)
        self.code = d / "code" / "syllaai"
        self.code.mkdir(parents=True)
        for n in ("__init__.py", "__main__.py", "app.py"):
            (self.code / n).write_text("V = 'alt'\n", encoding="utf-8")
        (self.code.parent / "requirements.txt").write_text("requests\n", encoding="utf-8")
        zp = d / "SyllaAI-Paket" / "SyllaAI.zip"                  # cloud package next to the data folder
        zp.parent.mkdir()
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("SyllaAI/requirements.txt", "requests\n")
            for n in ("__init__.py", "__main__.py", "app.py"):
                z.writestr(f"SyllaAI/syllaai/{n}", "V = 'neu'\n")
        self.cfg = mock.Mock(extra={}, data_dir=str(self.st.root))

    def install(self):
        logs = []
        return selbst_update.check_and_install(self.cfg, base=self.code, log=logs.append), " ".join(logs)

    def failing_replace(self, fails):
        real = Path.replace

        def replace(p, target):
            if fails(p, Path(target)):
                raise PermissionError(13, "in use")
            return real(p, target)
        return mock.patch.object(Path, "replace", replace)

    def test_folder_in_use_keeps_the_old_version_and_leaves_no_rest(self):
        with self.failing_replace(lambda p, t: p.name == "syllaai" and t.name == "syllaai.alt"):
            ok, log = self.install()
        self.assertFalse(ok)
        self.assertIn("in Benutzung", log)
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = 'alt'\n")
        self.assertFalse(self.code.with_name("syllaai.neu").exists())
        self.assertTrue(self.install()[0])                         # the next check installs it

    def test_failed_swap_puts_the_old_version_back(self):
        with self.failing_replace(lambda p, t: p.name == "syllaai.neu"):
            ok, log = self.install()
        self.assertFalse(ok)
        self.assertIn("alte Version bleibt", log)
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = 'alt'\n")
        self.assertFalse(self.code.with_name("syllaai.alt").exists())

    def test_an_older_package_never_takes_the_device_back(self):
        """30.11.: the PC (main device) was ahead of the package in the cloud folder – the package must not win then."""
        zp = Path(self.cfg.data_dir).parent / "SyllaAI-Paket" / "SyllaAI.zip"

        def pack(version):
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr("SyllaAI/requirements.txt", "requests\n")
                z.writestr("SyllaAI/syllaai/__init__.py", f'__version__ = "{version}"\n')
                for n in ("__main__.py", "app.py"):
                    z.writestr(f"SyllaAI/syllaai/{n}", f"V = '{version}'\n")
        (self.code / "__init__.py").write_text('__version__ = "0.7.0"\n', encoding="utf-8")
        pack("0.6.0")
        ok, log = self.install()
        self.assertFalse(ok)
        self.assertIn("älter", log)
        self.assertEqual(self.install(), (False, ""))               # said once, not every 10 minutes
        self.assertEqual(selbst_update.installed_version(self.code), "0.7.0")
        pack("0.7.0")                                               # same version, other content (a fix) -> installed
        self.assertTrue(self.install()[0])
        self.assertEqual((self.code / "app.py").read_text(encoding="utf-8"), "V = '0.7.0'\n")
        pack("0.8.0")
        self.assertTrue(self.install()[0])
        self.assertEqual(selbst_update.installed_version(self.code), "0.8.0")

    def test_no_update_while_another_process_of_this_device_runs(self):
        from syllaai import __main__ as m
        self.assertFalse(selbst_update.run_in_progress(self.st))                       # no lock
        lock = {"geraet": m.device_name(), "geraet_id": m.device_id(), "was": "run", "seit": "2026-11-30T12:05:00"}
        write_json(self.st.system("lock.json"), dict(lock, pid=os.getpid()))
        self.assertFalse(selbst_update.run_in_progress(self.st))                       # the app's own run: run_state covers it
        write_json(self.st.system("lock.json"), dict(lock, pid=os.getpid() + 1))
        with mock.patch.object(m, "pid_alive", return_value=True):
            self.assertTrue(selbst_update.run_in_progress(self.st))                    # scheduled hourly run is busy
        with mock.patch.object(m, "pid_alive", return_value=False):
            self.assertFalse(selbst_update.run_in_progress(self.st))                   # crashed run: does not block updates
        write_json(self.st.system("lock.json"), dict(lock, geraet="anderes", geraet_id="x" * 12, pid=1))
        with mock.patch.object(m, "pid_alive", return_value=True):
            self.assertFalse(selbst_update.run_in_progress(self.st))                   # another device: its own code

    def test_updater_thread_starts_on_windows_but_no_run_inside_the_app(self):
        started = []
        with mock.patch.object(selbst_update.threading, "Thread", side_effect=lambda **k: started.append(k["target"].__name__) or mock.Mock()), \
                mock.patch.object(selbst_update.sys, "platform", "win32"):
            selbst_update.start(self.st, mock.Mock(extra={}, data_dir="C:/x/iCloudDrive/SyllaAI"), {"laeuft": False})
        self.assertEqual(started, ["updater"])
        started.clear()
        with mock.patch.object(selbst_update.threading, "Thread", side_effect=lambda **k: started.append(k["target"].__name__) or mock.Mock()), \
                mock.patch.object(selbst_update.sys, "platform", "linux"):
            selbst_update.start(self.st, mock.Mock(extra={}, data_dir="/x"), {"laeuft": False})
        self.assertEqual(started, [])


class TestMacBundleIcon(unittest.TestCase):
    """0.8.0 edited the applet's Info.plist to show the icon – macOS then refused the app its files in iCloud Drive
    (the file belongs to the signature). The icon is set next to the signed files, and a changed Info.plist is put back."""

    def bundles(self, d, **info):
        import plistlib
        apps, cfg = Path(d) / "Applications", Path(d) / "cfg"
        cfg.mkdir()
        for name in symbole.MAC_APPS:
            (apps / name / "Contents" / "Resources").mkdir(parents=True)
            with open(apps / name / "Contents" / "Info.plist", "wb") as f:
                plistlib.dump({"CFBundleIconFile": "applet", "CFBundleName": "x", **info}, f)
        return apps, cfg

    def test_icon_is_set_without_touching_the_signed_files(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d, CFBundleIconName="applet")
            before = {n: (apps / n / "Contents" / "Info.plist").read_bytes() for n in symbole.MAC_APPS}
            with mock.patch.object(symbole, "_mac_icon", return_value=True) as icon, mock.patch.object(symbole.subprocess, "run") as run:
                self.assertTrue(symbole._mac(cfg, apps))
                self.assertEqual(icon.call_count, 2)
                run.assert_not_called()                                   # nothing compiled, nothing copied into the bundle
                self.assertFalse(symbole._mac(cfg, apps))                 # done once
                self.assertEqual(icon.call_count, 2)
            for n in symbole.MAC_APPS:
                self.assertEqual((apps / n / "Contents" / "Info.plist").read_bytes(), before[n])
                self.assertFalse((apps / n / "Contents" / "Resources" / "applet.icns").exists())

    def test_failed_icon_is_tried_again_next_start(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d, CFBundleIconName="applet")
            with mock.patch.object(symbole, "_mac_icon", return_value=False) as icon:
                self.assertFalse(symbole._mac(cfg, apps))
                self.assertFalse(symbole._mac(cfg, apps))
                self.assertEqual(icon.call_count, 4)

    @unittest.skipIf(sys.platform == "win32", "Mac feature; Windows reads links back in another spelling")
    def test_desktop_link_is_made_again_with_the_new_icon(self):
        # Finder remembers the picture of a link: users on the newest version still saw the 0.7.0 icon on the Desktop
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d, CFBundleIconName="applet")
            desk = Path(d) / "Desktop"
            desk.mkdir()
            ours, foreign, plain = desk / "Mr. Mackey", desk / "Other", desk / "notes.txt"
            os.symlink(apps / "SyllaAI.app", ours)
            os.symlink(Path(d) / "cfg", foreign)
            plain.write_text("x", encoding="utf-8")
            with mock.patch.object(symbole, "_mac_icon", return_value=True), \
                    mock.patch.object(symbole.os, "symlink", wraps=os.symlink) as made:
                self.assertTrue(symbole._mac(cfg, apps, desk))
                made.assert_called_once_with(str(apps / "SyllaAI.app"), ours)      # only our link, made again
                self.assertFalse(symbole._mac(cfg, apps, desk))                    # done once
                made.assert_called_once()
            self.assertTrue(ours.is_symlink())
            self.assertEqual(Path(os.readlink(ours)), apps / "SyllaAI.app")
            self.assertEqual(Path(os.readlink(foreign)), Path(d) / "cfg")
            self.assertEqual(plain.read_text(encoding="utf-8"), "x")

    @unittest.skipIf(sys.platform == "win32", "Mac feature; Windows reads links back in another spelling")
    def test_desktop_link_stays_when_the_icon_could_not_be_set(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d, CFBundleIconName="applet")
            desk = Path(d) / "Desktop"
            desk.mkdir()
            os.symlink(apps / "SyllaAI.app", desk / "Mr. Mackey")
            logs = []
            with mock.patch.object(symbole, "_mac_icon", return_value=False), mock.patch.object(symbole, "_mac_links") as links:
                self.assertFalse(symbole._mac(cfg, apps, desk, logs.append))
                links.assert_not_called()
            self.assertEqual(len(logs), 1)
            self.assertIn("SyllaAI.app", logs[0])

    def test_a_file_named_like_the_link_is_never_removed(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d, CFBundleIconName="applet")
            desk = Path(d) / "Desktop"
            desk.mkdir()
            (desk / "Mr. Mackey").write_text("my own file", encoding="utf-8")
            self.assertEqual(symbole._mac_links(desk, [apps / n for n in symbole.MAC_APPS]), 0)
            self.assertEqual((desk / "Mr. Mackey").read_text(encoding="utf-8"), "my own file")

    def test_info_plist_changed_by_0_8_0_is_put_back(self):
        import plistlib
        with tempfile.TemporaryDirectory() as d:
            apps, cfg = self.bundles(d)                                   # the entry is missing: 0.8.0 was here
            original = plistlib.dumps({"CFBundleIconFile": "applet", "CFBundleIconName": "applet", "CFBundleName": "orig"})

            def osacompile(cmd, **kw):
                out = Path(cmd[cmd.index("-o") + 1])
                (out / "Contents").mkdir(parents=True)
                (out / "Contents" / "Info.plist").write_bytes(original)
                return mock.Mock(returncode=0)
            with mock.patch.object(symbole.subprocess, "run", side_effect=osacompile), mock.patch.object(symbole, "_mac_icon", return_value=True):
                self.assertTrue(symbole._mac(cfg, apps))
            for n in symbole.MAC_APPS:
                self.assertEqual((apps / n / "Contents" / "Info.plist").read_bytes(), original)

    # ---- one app instead of two (up to 0.8.2: SyllaAI.app + launcher "Mr. Mackey.app") ----

    def old_install(self, d, launcher=True):
        apps, cfg, desk = Path(d) / "Applications", Path(d) / "cfg", Path(d) / "Desktop"
        (cfg / "bin").mkdir(parents=True)
        (cfg / "bin" / "syllaai").write_text("#!/bin/bash\n", encoding="utf-8")
        desk.mkdir()
        self.applet(apps / "SyllaAI.app", "do shell script \"'x/bin/syllaai' app\"")
        if launcher:
            self.applet(apps / "Mr. Mackey.app", "do shell script \"open '" + str(apps / "SyllaAI.app") + "'\"")
        return apps, cfg, desk

    @staticmethod
    def applet(bundle, script):
        (bundle / "Contents" / "MacOS").mkdir(parents=True)
        (bundle / "Contents" / "MacOS" / "applet").write_bytes(b"x")
        (bundle / "Contents" / "Resources" / "Scripts").mkdir(parents=True)
        (bundle / "Contents" / "Resources" / "Scripts" / "main.scpt").write_bytes(b"FasdUAS" + script.encode("utf-16-be"))

    def osacompile(self):
        def run(cmd, **kw):
            out = Path(cmd[cmd.index("-o") + 1])
            self.assertEqual(out.name, "Mr. Mackey.app")     # osacompile names the app after the file it writes
            self.applet(out, cmd[cmd.index("-e") + 1])
            return mock.Mock(returncode=0)
        return mock.patch.object(symbole.subprocess, "run", side_effect=run)

    @unittest.skipIf(sys.platform == "win32", "Mac feature")
    def test_launcher_becomes_the_app_and_the_old_app_stays_while_it_may_be_in_use(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg, desk = self.old_install(d)
            os.symlink(apps / "SyllaAI.app", desk / "Mr. Mackey")
            (cfg / "symbol.sha256").write_text("old", encoding="utf-8")
            with self.osacompile() as run:
                self.assertTrue(symbole._mac_umzug(cfg, apps, desk, alt_frei=False))
                self.assertTrue(symbole._mac_script_hat(apps / "Mr. Mackey.app", str(cfg) + "/bin/syllaai' app"))
                self.assertTrue(symbole._mac_script_hat(apps / "Mr. Mackey.app", "SYLLAAI_START=mackey "))
                self.assertEqual(Path(os.readlink(desk / "Mr. Mackey")), apps / "Mr. Mackey.app")
                self.assertTrue((apps / "SyllaAI.app").is_dir())              # this program may run from it
                self.assertFalse((cfg / "symbol.sha256").exists())            # icon is set again
                self.assertFalse(symbole._mac_umzug(cfg, apps, desk, alt_frei=False))     # nothing left to do
                self.assertEqual(run.call_count, 1)
                self.assertTrue(symbole._mac_umzug(cfg, apps, desk, alt_frei=True))       # started from the new app
                self.assertFalse((apps / "SyllaAI.app").exists())
                self.assertFalse(symbole._mac_umzug(cfg, apps, desk, alt_frei=True))
                self.assertEqual(run.call_count, 1)
            self.assertEqual([p.name for p in apps.iterdir()], ["Mr. Mackey.app"])

    @unittest.skipIf(sys.platform == "win32", "Mac feature; a Windows path has backslashes and is refused earlier")
    def test_old_app_is_kept_when_the_new_one_cannot_be_built(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg, desk = self.old_install(d)
            logs = []
            with mock.patch.object(symbole.subprocess, "run", side_effect=OSError("no osacompile")):
                self.assertFalse(symbole._mac_umzug(cfg, apps, desk, alt_frei=True, log=logs.append))
            self.assertTrue((apps / "SyllaAI.app").is_dir())
            self.assertTrue(symbole._mac_script_hat(apps / "Mr. Mackey.app", "SyllaAI.app"))      # launcher untouched
            self.assertEqual(len(logs), 1)

    def test_a_foreign_app_with_our_name_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg, desk = self.old_install(d, launcher=False)
            (apps / "Mr. Mackey.app" / "Contents").mkdir(parents=True)
            (apps / "Mr. Mackey.app" / "Contents" / "mine.txt").write_text("x", encoding="utf-8")
            with self.osacompile() as run:
                self.assertFalse(symbole._mac_umzug(cfg, apps, desk, alt_frei=True))
                run.assert_not_called()
            self.assertTrue((apps / "Mr. Mackey.app" / "Contents" / "mine.txt").is_file())
            self.assertTrue((apps / "SyllaAI.app").is_dir())

    def test_fresh_install_has_nothing_to_move(self):
        with tempfile.TemporaryDirectory() as d:
            apps, cfg, desk = self.old_install(d)
            shutil.rmtree(apps / "SyllaAI.app")
            with self.osacompile() as run:
                self.assertFalse(symbole._mac_umzug(cfg, apps, desk, alt_frei=True))
                run.assert_not_called()

    def test_installer_and_app_build_the_same_app(self):
        s = (Path(__file__).resolve().parents[1] / "install_mac.sh").read_text(encoding="utf-8")
        line = symbole.mac_applet_script(Path("$HOME_APP")).replace('"', '\\"')
        self.assertIn('osacompile -o "$APPDIR" -e "' + line + '"', s)
        self.assertNotIn("applet.icns", s)                    # nothing is written into the app after it is built

    def test_installer_never_edits_info_plist(self):
        s = (Path(__file__).resolve().parents[1] / "install_mac.sh").read_text(encoding="utf-8")
        self.assertNotIn("plutil -remove", s)
        self.assertNotIn("PlistBuddy", s)


if __name__ == "__main__":
    unittest.main()
