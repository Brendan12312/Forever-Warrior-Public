"""Fail closed on unexpected index entries and package only checked-in UTF-8 text."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = frozenset(Path(__file__).resolve().with_name("files.txt").read_text(encoding="utf-8").splitlines())
SENSITIVE = re.compile(
    rb"-----BEGIN (?:OPENSSH |EC |RSA )?PRIVATE KEY-----|"
    rb"\b(?:gh[pousr]_[\w]{25,}|github_pat_[\w]{25,}|sk-[A-Za-z0-9_-]{28,})|"
    rb"(?i:\b(?:secret|access_token|authorization|password|api_key)\s*[:=]\s*[\x22\x27]?[a-zA-Z0-9_./+=-]{16,})|"
    rb"(?i:[a-z]:[\\/]users[\\/]|/(?:home|Users)/[\w.-][^/\r\n]*/)|"
    rb"\b\d{5,}#\d+\b"
)
FORBIDDEN = {"raw","wtf","savedvariables","credentials","snapshots","wcl_data","private",
             "backups","jobs","node_modules",".codex",".git","dist",".env","__pycache__"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inspect(name, data, mode="100644"):
    require(name in ALLOWED, "unexpected file in index")
    require(mode == "100644", "symlink, submodule or executable in index")
    require(all(x not in FORBIDDEN | {".", "..", ""} for x in name.lower().split("/"))
            and not any(c in name for c in "\\:") and name.isascii(), "unsafe filename")
    require(len(data) <= 180000 and b"\0" not in data and b"\r" not in data, "binary, large or non-LF file")
    data.decode("utf-8")
    require(not SENSITIVE.search(data), "sensitive content indicator in " + name)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, stdout=subprocess.PIPE,
                          check=True, timeout=25).stdout


def index(*, staged_only=False):
    top = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    require(top == ROOT, "wrong Git root")
    staged = {}
    for record in git("ls-files","--stage","-z").split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        name = path.decode("utf-8")
        mode, oid, stage = meta.decode("ascii").split()
        require(stage == "0" and name not in staged, "unresolved or duplicate index entry")
        require(name in ALLOWED and mode=="100644", "unapproved path or file type in index")
        data = git("cat-file","blob",oid)
        inspect(name, data, mode)
        if not staged_only:
            working = ROOT / name
            require(working.resolve() == working and working.read_bytes() == data,
                    "unstaged modification or linked file")
        staged[name] = data
    require(set(staged) == ALLOWED, "missing approved files")
    return staged


def archive(files):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",compression=zipfile.ZIP_STORED) as z:
        for path, data in sorted(files.items()):
            info=zipfile.ZipInfo(path, date_time=(1980,1,1,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            z.writestr(info,data)
    return buf.getvalue()


def check_zip(data, expected):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        members=z.infolist()
        require(len(members)==len(expected) and set(z.namelist())==set(expected),
                "unexpected, missing or duplicate archive members")
        for item in members:
            require(item.file_size==len(expected[item.filename]) and item.external_attr>>16==0o100644,
                    "incorrect size or metadata")
            require(z.read(item)==expected[item.filename],"archive payload mismatch")
    require(data==archive(expected),"non-canonical ZIP")


def addon(path):
    """Offline contract for a flat addon made of one .toc and literal Lua modules."""
    path=Path(path).absolute()
    require(path.resolve()==path and path.is_dir(),"no links or redirects")
    entries=list(path.iterdir())
    require(all(p.is_file() and p.resolve()==p and p.suffix in (".toc",".lua") for p in entries),
            "unsupported or linked module")
    toc=path / (path.name+".toc")
    require(toc in entries and sum(p.suffix==".toc" for p in entries)==1,"one matching TOC required")
    text=toc.read_text(encoding="utf-8-sig")
    require(re.findall(r"^##\s*Interface:\s*(\d+)\s*$",text,re.M)==["16001"],"interface mismatch")
    refs=[x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]
    require(refs and len(refs)==len(set(x.casefold() for x in refs)),"missing or duplicate load entries")
    require(all(re.fullmatch(r"[A-Za-z0-9_-]+\.lua",x) for x in refs),"invalid TOC path")
    require(set(refs)=={p.name for p in entries if p.suffix==".lua"},"TOC and module inventory differ")
    files={p.name:p.read_bytes() for p in entries}
    require(all(x.strip() for x in files.values()),"empty module")
    return files
