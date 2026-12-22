"""Run CI locally or on GitHub. Never read the installed game or a live review queue."""
import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import ROOT, addon, archive, check_zip, git, index, require, sha

OUT=ROOT / "dist"
BUNDLE="review-tools.zip"


def offline(event,args):
    if event in {"subprocess.Popen","os.system","os.startfile","socket.connect","socket.getaddrinfo"}:
        raise RuntimeError("process or network operation attempted by an offline test")


def suite(folder, expected):
    tests=unittest.TestLoader().discover(str(folder),pattern="test_*.py")
    require(tests.countTestCases()>=expected,"missing tests")
    run=unittest.TextTestRunner(verbosity=1).run(tests)
    require(run.wasSuccessful() and not run.skipped and not run.expectedFailures and
            run.testsRun==tests.countTestCases(),"failed, incomplete or skipped tests")
    return run.testsRun


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=["policy","build","verify","addon"])
    parser.add_argument("--folder",type=Path)
    args=parser.parse_args()
    if args.task=="addon":
        require(args.folder is not None,"pass an explicit flat addon folder")
        members=addon(args.folder)
        check_zip(archive(members),members)
        print("Offline TOC and byte check passed for",len(members),"files")
        return

    files=index()
    revision=git("rev-parse","--verify","HEAD").decode().strip()
    if os.environ.get("GITHUB_SHA"):
        require(revision==os.environ["GITHUB_SHA"],"unexpected revision")
    candidate={n:d for n,d in files.items() if n.startswith("review/")}
    result={"revision":revision,"approved_files":len(files),"task":args.task}
    os.environ["FW_OFFLINE_TEST"]="1"
    sys.addaudithook(offline)
    result["policy_tests"]=suite(ROOT/"ci",22)
    if args.task!="policy":
        require(sys.platform=="win32","Windows required for the broker tests")
        blob=archive(candidate)
        result.update(package_sha256=sha(blob),package_files=len(candidate))
        check_zip(blob,dict(reversed(list(candidate.items()))))
        require(archive(dict(reversed(list(candidate.items()))))==blob,"non-reproducible package")
        require(OUT.resolve()==OUT,"unsafe output location")
        if args.task=="build":
            result["broker_tests"]=suite(ROOT/"review",38)
            OUT.mkdir(exist_ok=True)
            for name,data in ((BUNDLE,blob),("receipt.json",(json.dumps(result,sort_keys=True)+"\n").encode())):
                dest=OUT/name
                if dest.exists():
                    require(dest.resolve()==dest and dest.read_bytes()==data,"existing output differs, use a clean checkout")
                else:
                    with dest.open("xb") as f:f.write(data)
        else:
            receipt=json.loads((OUT/"receipt.json").read_text(encoding="utf8"))
            expected={**result,"task":"build"}
            require(all(receipt.get(k)==v for k,v in expected.items()),"stale build receipt")
            got=(OUT/BUNDLE).read_bytes()
            check_zip(got,candidate)
            with TemporaryDirectory(prefix="fw-package-") as td:
                # Only materialize the exact approved payloads after checking the entire archive.
                import io
                import zipfile
                with zipfile.ZipFile(io.BytesIO(got)) as z:
                    for name in candidate:
                        p=Path(td)/name
                        p.parent.mkdir(parents=True,exist_ok=True)
                        with p.open("xb") as f:f.write(z.read(name))
                result["broker_tests"]=suite(Path(td).resolve(strict=True)/"review",38)
                require(receipt.get("broker_tests")==result["broker_tests"],"test count changed")
    print(json.dumps(result,sort_keys=True))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a",encoding="utf8") as stream:
            stream.write("## Forever Warrior · "+args.task+"\n\n")
            for k,v in result.items():
                stream.write("- "+k.replace("_"," ")+" — "+str(v)+"\n")


if __name__=="__main__":
    main()
