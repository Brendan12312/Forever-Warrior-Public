"""Check only staged text. Cache verified archives for an offline Windows hook."""
import argparse
import io
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import policy as p  # noqa: E402

SOURCES = {
    "win32": [
        ("ruff",
         "https://files.pythonhosted.org/packages/78/5d/dea1523ad4c93242561f12253f1abf8007da8f065670190e1262fc6144a5/ruff-0.17.8-py3-none-win_amd64.whl",
         "8113402adfdac5d658656755bc8c56f457d28a9396aa6668c97d14df7f6a46d2"),
        ("actionlint",
         "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_windows_amd64.zip",
         "6e7241b51e6817ea6a047693d8e6fed13b31819c9a0dd6c5a726e1592d22f6e9"),
    ],
    "linux": [
        ("ruff",
         "https://files.pythonhosted.org/packages/7e/b2/8c90754ea9ee2adb2b91b2fcf9f38f5e2ca85b8f71c9dbc41f0c01c2fccb/ruff-0.17.8-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
         "c7bd5ecaa7d7546b337e0219be60a935b1bb9ef390fa337c7879b691bc022824"),
        ("actionlint",
         "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz",
         "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8"),
    ],
}


def tool(name, url, digest, cache, work, offline):
    archive = cache / digest
    if not archive.exists():
        p.require(not offline, "Missing linter cache. Run ci/lint.py install again.")
        with urllib.request.urlopen(url, timeout=45) as response:
            content = response.read(64_000_000)
        p.require(p.sha(content) == digest, "linter download mismatch")
        with archive.open("xb") as stream:
            stream.write(content)
    p.require(archive.resolve() == archive, "redirected linter archive")
    data = archive.read_bytes()
    p.require(p.sha(data) == digest, "corrupt linter cache")
    exe = name + (".exe" if sys.platform == "win32" else "")
    if url.endswith(".tar.gz"):
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
            item, = [m for m in package if m.isfile() and m.name in (exe, "./" + exe)]
            payload = package.extractfile(item).read()
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            member, = [s for s in package.namelist() if s.split("/")[-1] == exe]
            payload = package.read(member)
    path = work / exe
    with path.open("xb") as stream:
        stream.write(payload)
    path.chmod(0o700)
    return path


def check(files, cache, offline):
    p.require(platform.machine().lower() in ("amd64", "x86_64") and sys.platform in SOURCES,
              "linter requires Windows x64 or Linux x64")
    with TemporaryDirectory(prefix="fw-lint-") as td:
        work = Path(td).resolve(strict=True)
        for name, data in files.items():
            target = work / name
            target.parent.mkdir(exist_ok=True, parents=True)
            with target.open("xb") as stream:
                stream.write(data)
        for name, url, digest in SOURCES[sys.platform]:
            path = tool(name, url, digest, cache, work, offline)
            args = (["check", "--no-cache", "--isolated", "--target-version", "py311",
                     "--select", "F,E4,E9,B,PLE", "ci", "review"] if name == "ruff"
                    else ["-no-color", ".github/workflows/ci.yml"])
            result = subprocess.run([path, *args], cwd=work, timeout=60,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                sys.stderr.buffer.write(result.stdout)
                raise ValueError(name + " rejected the index")
            print(name, "passed")


def install(cache, files):
    p.require(sys.platform == "win32", "this installer is for Windows")
    hook = p.ROOT / ".git/hooks/pre-commit"
    configured = Path(os.fsdecode(p.git("rev-parse", "--git-path", "hooks").strip()))
    p.require((p.ROOT / configured).resolve() == hook.parent == hook.parent.resolve(),
              "existing custom Git hook directory")
    # Freeze the reviewed validator outside the checkout. Do not import proposed code.
    names = ["ci/lint.py", "ci/policy.py", "ci/files.txt"]
    key = p.sha(b"".join(files[n] for n in names))
    snapshot = cache / key
    p.require(snapshot.resolve() == snapshot, "unsafe hook directory")
    (snapshot / "ci").mkdir(parents=True, exist_ok=True)
    for name in names:
        dest = snapshot / name
        p.require(dest.resolve() == dest, "unsafe validator path")
        if not dest.exists():
            with dest.open("xb") as stream:
                stream.write(files[name])
        p.require(dest.read_bytes() == files[name], "validator copy differs")
    python = Path(sys.executable).resolve().as_posix()
    runner = (snapshot / "ci/lint.py").as_posix()
    marker = "# Forever Warrior offline validation v1"
    script = (f"#!{python}\n{marker}\nimport subprocess, sys\n"
              f"sys.exit(subprocess.call([{python!r}, '-I', '-B', '-X', 'utf8', {runner!r}, 'hook']))\n")
    if os.path.lexists(hook):
        p.require(hook.resolve() == hook and hook.is_file() and
                  hook.read_text(encoding="utf-8").splitlines()[1:2] == [marker],
                  "refusing to replace an existing hook")
    temp = hook.with_suffix(".fw-new")
    with temp.open("xb") as stream:
        stream.write(script.encode("utf-8"))
    temp.chmod(0o755)
    temp.replace(hook)
    print("Installed for this checkout only.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["ci", "install", "hook"])
    mode = parser.parse_args().mode
    offline = mode == "hook"
    if offline:
        p.ROOT = Path.cwd().resolve()
    files = p.index(staged_only=offline)
    p.require(files["ci/files.txt"] == (HERE / "files.txt").read_bytes(),
              "allowlist changed. Review and reinstall before committing.")
    if mode == "ci":
        with TemporaryDirectory(prefix="fw-linters-") as folder:
            check(files, Path(folder).resolve(), False)
        return
    cache = p.ROOT / ".git/forever-tools"
    p.require(cache.resolve() == cache and cache.parent.is_dir(), "requires a normal .git directory")
    cache.mkdir(exist_ok=True)
    check(files, cache, offline)
    if mode == "install":
        install(cache, files)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Validation stopped: {exc}")
