import json, os, stat, ssl, tempfile, unittest, zipfile, sys
from pathlib import Path
from unittest.mock import patch
from portable_support import VERSION,settings_path,tls_context,open_directory
from core import Client
sys.path.insert(0,str(Path(__file__).resolve().parent/"tools"))
from packaging_common import PLATFORMS,digest,validate_member,validate_platform_zip
from combine_portable import combine

class PortableTests(unittest.TestCase):
    def test_win_settings(self):
        self.assertEqual(settings_path("win32",Path("/home/test"),"/local-data"),Path("/local-data/ZadarmaArchive/settings.json"))
    def test_macos_settings(self):
        self.assertEqual(settings_path("darwin",Path("/Users/test")),Path("/Users/test/Library/Application Support/ZadarmaArchive/settings.json"))
    def test_linux_settings(self):
        self.assertEqual(settings_path("linux",Path("/home/test")),Path("/home/test/.config/ZadarmaArchive/settings.json"))
    def test_mac_open_directory_no_shell(self):
        with patch("portable_support.sys.platform","darwin"),patch("portable_support.subprocess.Popen") as popen:
            open_directory("a folder")
            popen.assert_called_once_with(["/usr/bin/open",str(Path("a folder").resolve())])
    def test_tls_verified(self):
        c=tls_context(False)
        self.assertEqual(c.verify_mode,ssl.CERT_REQUIRED)
        self.assertTrue(c.check_hostname)
    def test_frozen_tls_missing_bundle_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises((FileNotFoundError,ssl.SSLError)):tls_context(True,d)
    def test_frozen_tls_bundled_ca(self):
        # On native build hosts the pinned certifi is installed.
        try:import certifi
        except ImportError:self.skipTest("build-only certifi unavailable")
        with tempfile.TemporaryDirectory() as d:
            from shutil import copyfile
            copyfile(certifi.where(),Path(d)/"cacert.pem")
            c=tls_context(True,d)
            self.assertTrue(c.check_hostname)
            self.assertEqual(c.verify_mode,ssl.CERT_REQUIRED)
            self.assertGreater(c.cert_store_stats()["x509_ca"],0)
    def test_no_path_traversal(self):
        for name in ("../escape","a/../bad","/root","C:/root","bad\\name"):
            with self.assertRaises(ValueError):validate_member(name)
    @staticmethod
    def fixtures(root):
        for target,(folder,exe) in PLATFORMS.items():
            dest=root/target;dest.mkdir()
            zpath=dest/f"Zadarma_Archive_{VERSION}_{target}.zip"
            with zipfile.ZipFile(zpath,"w") as z:
                zi=zipfile.ZipInfo(folder+"/"+exe)
                zi.create_system=3;zi.external_attr=(stat.S_IFREG|0o755)<<16
                z.writestr(zi,b"fixture-only, not an actual executable")
                if target.startswith("macos"):
                    zi=zipfile.ZipInfo(folder+"/Zadarma Archive.app/Contents/Frameworks/link.dylib")
                    zi.create_system=3;zi.external_attr=(stat.S_IFLNK|0o777)<<16
                    z.writestr(zi,b"real.dylib")
            (dest/f"BUILD_{target}.json").write_text(json.dumps({"version":VERSION,"target":target,"status":"PASS","frozen":True,"filename":zpath.name,"sha256":digest(zpath),"commit":"fixture"}))
    def test_combined_preserves_modes_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"inputs";root.mkdir();self.fixtures(root)
            combined=combine(root,Path(d)/"output")
            with zipfile.ZipFile(combined) as z:
                for target,(folder,exe) in PLATFORMS.items():
                    self.assertTrue((z.getinfo(folder+"/"+exe).external_attr>>16)&stat.S_IXUSR)
                    if target.startswith("macos"):
                        link=z.getinfo(folder+"/Zadarma Archive.app/Contents/Frameworks/link.dylib")
                        self.assertTrue(stat.S_ISLNK(link.external_attr>>16))
                        self.assertEqual(z.read(link),b"real.dylib")
                self.assertIsNone(z.testzip())
    def test_combined_rejects_bad_digest(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"inputs";root.mkdir();self.fixtures(root)
            file=next(root.rglob("BUILD_macos-intel.json"));data=json.loads(file.read_text())
            data["sha256"]="0"*64;file.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,"SHA256"):combine(root,Path(d)/"output")
    def test_combined_rejects_failed_smoke(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"inputs";root.mkdir();self.fixtures(root)
            file=next(root.rglob("BUILD_macos-arm64.json"));data=json.loads(file.read_text())
            data["status"]="FAIL";file.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,"Unverified"):combine(root,Path(d)/"output")
    def test_combined_rejects_mixed_commits(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"inputs";root.mkdir();self.fixtures(root)
            file=next(root.rglob("BUILD_macos-arm64.json"));data=json.loads(file.read_text())
            data["commit"]="another-commit";file.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,"different commits"):combine(root,Path(d)/"output")

if __name__=="__main__":unittest.main()
