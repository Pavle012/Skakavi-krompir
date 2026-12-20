"""The self-updater: version comparison, release parsing, picking the asset and swapping the executable."""

import json
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from shared import updater
from shared.updater import UpdateError

ELF = b"\x7fELF" + b"\0" * 60
EXE = b"MZ" + b"\0" * 60


def release(tag="v3.6.0", assets=()):
    return updater.Release(tag, tuple(assets))


class VersionTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updater.parse_version("v3.5.0"), (3, 5, 0))
        self.assertEqual(updater.parse_version("3.10"), (3, 10))
        self.assertEqual(updater.parse_version(" V4.0.1-beta"), (4, 0, 1))
        for bad in ("", "latest", None, "nightly-2026"):
            self.assertIsNone(updater.parse_version(bad))

    def test_is_newer_compares_numbers_not_text(self):
        self.assertTrue(updater.is_newer("v3.10.0", "3.9.0"))
        self.assertTrue(updater.is_newer("3.5.1", "3.5.0"))
        self.assertTrue(updater.is_newer("4", "3.9.9"))
        self.assertFalse(updater.is_newer("v3.5.0", "3.5.0"))
        self.assertFalse(updater.is_newer("3.5", "3.5.0"))  # missing parts count as zero
        self.assertFalse(updater.is_newer("3.4.9", "3.5.0"))

    def test_unreadable_versions_are_never_an_update(self):
        self.assertFalse(updater.is_newer("nightly", "3.5.0"))
        self.assertFalse(updater.is_newer("3.6.0", "dev"))

    def test_skipped_version_matches_only_that_release(self):
        self.assertTrue(updater.is_skipped(release("v3.6.0"), "v3.6.0"))
        self.assertTrue(updater.is_skipped(release("v3.6.0"), "3.6"))
        self.assertFalse(updater.is_skipped(release("v3.7.0"), "v3.6.0"))
        self.assertFalse(updater.is_skipped(release("v3.6.0"), ""))


class ParseReleaseTests(unittest.TestCase):
    def test_service_shape(self):
        parsed = updater.parse_release({"tag": "v3.6.0", "assets": [{"name": "a", "size": 5, "url": "https://x/a"}]})
        self.assertEqual(parsed, release("v3.6.0", [updater.Asset("a", 5, "https://x/a")]))

    def test_github_shape(self):
        parsed = updater.parse_release({"tag_name": "v3.6.0", "assets": [
            {"name": "a", "size": 5, "browser_download_url": "https://x/a"}]})
        self.assertEqual(parsed.asset("a").url, "https://x/a")
        self.assertEqual(parsed.version, "3.6.0")

    def test_prereleases_and_drafts_are_left_alone(self):
        self.assertIsNone(updater.parse_release({"tag_name": "v3.6.0", "prerelease": True, "assets": []}))
        self.assertIsNone(updater.parse_release({"tag_name": "v3.6.0", "draft": True, "assets": []}))

    def test_junk_is_rejected(self):
        for junk in (None, [], {}, {"tag_name": "nightly"}, {"tag_name": 5}):
            self.assertIsNone(updater.parse_release(junk))

    def test_bad_assets_are_skipped(self):
        parsed = updater.parse_release({"tag": "v1.0", "assets": [None, {"name": "a"}, {"name": "b", "url": "u"}]})
        self.assertEqual([a.name for a in parsed.assets], ["b"])


class FetchTests(unittest.TestCase):
    def test_falls_back_to_github_when_the_service_is_down(self):
        answers = {updater.GITHUB_RELEASE_URL: {"tag_name": "v3.6.0", "assets": []}}

        def fake(url, timeout):
            if url not in answers:
                raise OSError("service down")
            return answers[url]

        with mock.patch.object(updater, "_get_json", fake):
            self.assertEqual(updater.fetch_latest_release().tag, "v3.6.0")

    def test_fails_with_a_check_error_when_nothing_answers(self):
        with mock.patch.object(updater, "_get_json", side_effect=OSError("offline")):
            with self.assertRaises(UpdateError) as ctx:
                updater.fetch_latest_release()
        self.assertEqual(ctx.exception.code, "check")

    def test_a_bad_answer_from_the_service_falls_through_too(self):
        calls = []

        def fake(url, timeout):
            calls.append(url)
            return {"tag_name": "v3.6.0", "assets": []} if url == updater.GITHUB_RELEASE_URL else {"oops": 1}

        with mock.patch.object(updater, "_get_json", fake):
            self.assertEqual(updater.fetch_latest_release().tag, "v3.6.0")
        self.assertEqual(len(calls), 2)

    def test_check_for_update_only_reports_newer_releases(self):
        with mock.patch.object(updater, "fetch_latest_release", return_value=release("v3.6.0")):
            self.assertEqual(updater.check_for_update("3.5.0").tag, "v3.6.0")
            self.assertIsNone(updater.check_for_update("3.6.0"))
            self.assertIsNone(updater.check_for_update("4.0.0"))


class LocalServerTests(unittest.TestCase):
    """The whole path over real HTTP: ask the service for the release, download the build, install it."""

    def setUp(self):
        payload = ELF + b"new game" * 20000  # big enough to arrive in several chunks
        server_box = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/release":
                    url = f"http://127.0.0.1:{server_box['server'].server_port}/download/game"
                    body = json.dumps({"tag": "v9.0.0", "assets": [
                        {"name": "Skakavi-Krompir-Linux-amd64", "size": len(payload), "url": url}]}).encode()
                elif self.path == "/download/game":
                    body = payload
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.payload = payload
        self.server = server_box["server"] = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def test_check_download_and_install(self):
        from shared import friends_client

        with mock.patch.object(friends_client, "DIRECTORY_URL", self.base):
            found = updater.check_for_update("3.5.0")
            self.assertEqual(found.tag, "v9.0.0")
            self.assertIsNone(updater.check_for_update("9.0.0"))
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "game")
            with open(target, "wb") as fh:
                fh.write(b"old")
            seen = []
            updater.install(found, target, system="Linux", machine="x86_64",
                            progress=lambda stage, done, total: seen.append((stage, done, total)))
            with open(target, "rb") as fh:
                self.assertEqual(fh.read(), self.payload)
            downloads = [s for s in seen if s[0] == "download"]
            self.assertGreater(len(downloads), 1, "progress is reported while downloading")
            self.assertEqual(downloads[-1], ("download", len(self.payload), len(self.payload)))
            self.assertEqual(os.listdir(tmp), ["game"])


class PlatformTests(unittest.TestCase):
    def test_asset_names_match_the_release_workflow(self):
        self.assertEqual(updater.platform_asset_name("Windows", "AMD64"), "Skakavi-Krompir-Windows.exe")
        self.assertEqual(updater.platform_asset_name("Linux", "x86_64"), "Skakavi-Krompir-Linux-amd64")
        self.assertEqual(updater.platform_asset_name("Linux", "aarch64"), "Skakavi-Krompir-Linux-arm64")
        self.assertIsNone(updater.platform_asset_name("Linux", "riscv64"))
        self.assertIsNone(updater.platform_asset_name("Darwin", "arm64"))

    def test_current_executable_refuses_scripts_and_missing_files(self):
        self.assertIsNone(updater.current_executable("/no/such/file"))
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "main.py")
            binary = os.path.join(tmp, "game")
            for path in (script, binary):
                open(path, "w").close()
            self.assertIsNone(updater.current_executable(script))
            self.assertEqual(updater.current_executable(binary), binary)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.target = os.path.join(self.dir, "game")
        with open(self.target, "wb") as fh:
            fh.write(b"old version")

    def remote(self, payload, name="Skakavi-Krompir-Linux-amd64", size=None):
        """A release whose asset is a local file (urllib reads file:// URLs just like https://)."""
        path = os.path.join(self.dir, "remote.bin")
        with open(path, "wb") as fh:
            fh.write(payload)
        url = "file://" + path
        return release(assets=[updater.Asset(name, len(payload) if size is None else size, url)])

    def listing(self):
        return sorted(os.listdir(self.dir))

    def test_linux_replaces_the_executable_and_makes_it_runnable(self):
        stages = []
        updater.install(self.remote(ELF), self.target, system="Linux", machine="x86_64",
                        progress=lambda stage, done, total: stages.append((stage, done, total)))
        with open(self.target, "rb") as fh:
            self.assertEqual(fh.read(), ELF)
        self.assertTrue(os.stat(self.target).st_mode & stat.S_IXUSR)
        self.assertIn(("download", len(ELF), len(ELF)), stages)
        self.assertEqual(stages[-1][0], "install")
        self.assertEqual(self.listing(), ["game", "remote.bin"])  # no staging file left behind

    def test_windows_keeps_the_old_exe_beside_the_new_one(self):
        updater.install(self.remote(EXE, name="Skakavi-Krompir-Windows.exe"), self.target,
                        system="Windows", machine="AMD64")
        with open(self.target, "rb") as fh:
            self.assertEqual(fh.read(), EXE)
        with open(self.target + ".old", "rb") as fh:
            self.assertEqual(fh.read(), b"old version")
        updater.cleanup_leftovers(self.target)
        self.assertFalse(os.path.exists(self.target + ".old"))

    def test_a_second_windows_update_replaces_the_previous_old_copy(self):
        for payload in (EXE, EXE + b"2"):
            updater.install(self.remote(payload, name="Skakavi-Krompir-Windows.exe"), self.target,
                            system="Windows", machine="AMD64")
        with open(self.target, "rb") as fh:
            self.assertEqual(fh.read(), EXE + b"2")

    def test_incomplete_download_changes_nothing(self):
        with self.assertRaises(UpdateError) as ctx:
            updater.install(self.remote(ELF, size=len(ELF) + 10), self.target, system="Linux", machine="x86_64")
        self.assertEqual(ctx.exception.code, "size")
        with open(self.target, "rb") as fh:
            self.assertEqual(fh.read(), b"old version")
        self.assertEqual(self.listing(), ["game", "remote.bin"])

    def test_download_that_is_not_a_program_changes_nothing(self):
        with self.assertRaises(UpdateError) as ctx:
            updater.install(self.remote(b"<html>rate limited</html>"), self.target, system="Linux", machine="x86_64")
        self.assertEqual(ctx.exception.code, "invalid")
        with open(self.target, "rb") as fh:
            self.assertEqual(fh.read(), b"old version")

    def test_unreachable_download_is_a_download_error(self):
        broken = release(assets=[updater.Asset("Skakavi-Krompir-Linux-amd64", 0, "file:///no/such/file")])
        with self.assertRaises(UpdateError) as ctx:
            updater.install(broken, self.target, system="Linux", machine="x86_64")
        self.assertEqual(ctx.exception.code, "download")

    def test_release_without_a_build_for_this_system(self):
        with self.assertRaises(UpdateError) as ctx:
            updater.install(self.remote(ELF, name="Skakavi-Krompir-Linux-arm64"), self.target,
                            system="Linux", machine="x86_64")
        self.assertEqual(ctx.exception.code, "no_asset")
        with self.assertRaises(UpdateError) as ctx:
            updater.install(self.remote(ELF), self.target, system="Darwin", machine="arm64")
        self.assertEqual(ctx.exception.code, "unsupported")

    def test_missing_target_is_unsupported(self):
        with self.assertRaises(UpdateError) as ctx:
            updater.install(self.remote(ELF), os.path.join(self.dir, "nope"), system="Linux", machine="x86_64")
        self.assertEqual(ctx.exception.code, "unsupported")


class PrivilegedInstallTests(unittest.TestCase):
    """A binary in a folder the player cannot write to (the .deb in /usr/local/bin) is installed through pkexec."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.target = os.path.join(self.tmp.name, "game")
        with open(self.target, "wb") as fh:
            fh.write(b"old version")
        self.payload = os.path.join(self.tmp.name, "remote.bin")
        with open(self.payload, "wb") as fh:
            fh.write(ELF)
        self.release = release(assets=[updater.Asset("Skakavi-Krompir-Linux-amd64", len(ELF), "file://" + self.payload)])
        patcher = mock.patch.object(updater.os, "access", lambda path, mode: path != self.tmp.name)  # "read-only"
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self, **kwargs):
        updater.install(self.release, self.target, system="Linux", machine="x86_64", **kwargs)

    def test_needs_admin_reports_an_unwritable_folder(self):
        self.assertTrue(updater.needs_admin(self.target, "Linux"))
        self.assertFalse(updater.needs_admin(self.target, "Windows"))

    def test_the_swap_is_done_by_pkexec(self):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        self.install(which=lambda name: "/usr/bin/pkexec", run=fake_run)
        command = calls[0]
        self.assertEqual(command[:2], ["/usr/bin/pkexec", "sh"])
        self.assertEqual(command[-1], self.target)
        self.assertFalse(os.path.exists(command[-2]), "the downloaded copy is deleted afterwards")

    def test_a_refused_password_is_reported(self):
        with self.assertRaises(UpdateError) as ctx:
            self.install(which=lambda name: "/usr/bin/pkexec",
                         run=lambda command, **kw: subprocess.CompletedProcess(command, 126))
        self.assertEqual(ctx.exception.code, "denied")

    def test_without_pkexec_it_cannot_be_installed(self):
        with self.assertRaises(UpdateError) as ctx:
            self.install(which=lambda name: None)
        self.assertEqual(ctx.exception.code, "not_writable")

    def test_windows_never_tries_pkexec(self):
        windows = release(assets=[updater.Asset("Skakavi-Krompir-Windows.exe", len(ELF), "file://" + self.payload)])
        with self.assertRaises(UpdateError) as ctx:
            updater.install(windows, self.target, system="Windows", machine="AMD64", which=lambda name: "/x/pkexec")
        self.assertEqual(ctx.exception.code, "not_writable")


class RelaunchTests(unittest.TestCase):
    def test_relaunch_starts_a_detached_process_without_onefile_variables(self):
        with mock.patch.dict(os.environ, {"NUITKA_ONEFILE_PARENT": "123", "KEEP": "1"}), \
                mock.patch("subprocess.Popen") as popen:
            updater.relaunch("/games/krompir", ["--data-dir", "x"])
        command = popen.call_args.args[0]
        kwargs = popen.call_args.kwargs
        self.assertEqual(command, ["/games/krompir", "--data-dir", "x"])
        self.assertNotIn("NUITKA_ONEFILE_PARENT", kwargs["env"])
        self.assertEqual(kwargs["env"]["KEEP"], "1")

    def test_a_failed_relaunch_does_not_raise(self):
        with mock.patch("subprocess.Popen", side_effect=OSError("gone")):
            updater.relaunch("/games/krompir", [])

    def test_schedule_relaunch_waits_for_exit(self):
        with mock.patch.object(updater.atexit, "register") as register:
            updater.schedule_relaunch("/games/krompir", ["a"])
        register.assert_called_once_with(updater.relaunch, "/games/krompir", ["a"])


class DeprecatedScriptUpdaterTests(unittest.TestCase):
    def test_the_scripts_old_releases_download_are_still_in_the_repository(self):
        from tests.helpers import ROOT

        for name in ("updater.sh", "updater.bat"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, name)), name)

    def test_start_update_is_deprecated(self):
        with mock.patch.object(updater.platform, "system", return_value="Plan9"), \
                self.assertWarns(DeprecationWarning):
            updater.start_update("game")


if __name__ == "__main__":
    unittest.main()
