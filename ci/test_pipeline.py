import tempfile
from pathlib import Path
import unittest
from policy import ROOT, addon, archive, check_zip, inspect


class Pipeline(unittest.TestCase):
    def test_reject_private_path(self):
        for name in ("private/records.csv","review/jobs/FW-111/answer.json","../logs.txt",".env","credentials.json"):
            with self.assertRaises(ValueError):inspect(name,b"data")

    def test_reject_credentials(self):
        with self.assertRaises(ValueError):inspect("README.md",b"ghp_"+b"a"*36)

    def test_path_patterns(self):
        inspect("README.md",b"filter /home/[^/]+/ and /users/[^/]+/")
        for prefix in [b"/home/",b"/Users/",b"C:\\Users\\"]:
            with self.assertRaises(ValueError):
                inspect("README.md",prefix+b"example-person/report.txt")

    def test_reject_non_text(self):
        with self.assertRaises(ValueError):inspect("README.md",b"a\0b")

    def test_reject_links(self):
        with self.assertRaises(ValueError):inspect("README.md",b"outside","120000")

    def test_canonical_package(self):
        a={"one":b"1","two":b"2"}
        b={"two":b"2","one":b"1"}
        self.assertEqual(archive(a),archive(b))
        check_zip(archive(a),b)

    def test_tamper_or_extra_member(self):
        for changed in ({"a":b"9"},{"a":b"1","b":b"2"},{"b":b"1"}):
            with self.assertRaises(ValueError):check_zip(archive(changed),{"a":b"1"})

    def test_synthetic_addon(self):
        files=addon(ROOT/"tests/fixtures/Sample")
        self.assertEqual(set(files),{"Sample.toc","Main.lua"})
        check_zip(archive(files),files)

    def test_bad_manifests(self):
        with tempfile.TemporaryDirectory(prefix="fw-toc-") as td:
            d=Path(td).resolve(strict=True)/"Toy"
            d.mkdir()
            (d/"A.lua").write_bytes(b"local x = 1\n")
            (d/"Toy.toc").write_bytes(b"## Interface: 16001\nA.lua\n")
            self.assertEqual(set(addon(d)),{"Toy.toc","A.lua"})
            for version,refs in (("1","A.lua"),("16001","Missing.lua"),("16001","A.lua\nA.lua"),
                                 ("16001","../A.lua"),("16001","a.lua"),("16001","")):
                (d/"Toy.toc").write_text("## Interface: "+version+"\n"+refs,encoding="utf-8")
                with self.assertRaises(ValueError):addon(d)
