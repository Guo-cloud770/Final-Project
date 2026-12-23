"""Build the private offline distribution from verified CPython archives and local code."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import runpy
import tarfile
import tempfile
import zipfile

import distribution

ROOT = Path(__file__).resolve().parent
DEST = distribution.PACKAGES
TARGETS = {
    "x86_64-apple-darwin":"mac-x64", "aarch64-apple-darwin":"mac-arm64",
    "x86_64-unknown-linux-gnu":"linux-x64", "aarch64-unknown-linux-gnu":"linux-arm64"
}
LOCK = json.loads((ROOT/"runtime-lock.json").read_bytes())
PLATFORM = runpy.run_path(str(ROOT/"platform"/"launcher.py"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def verified(folder,record):
    source = folder / record["filename"]
    if source.stat().st_size!=record["size"] or digest(source)!=record["sha256"]:
        raise ValueError("安装依赖与锁文件不同 "+str(source))
    return source


def sources():
    files = [ROOT/name for name in PLATFORM["MODULES"]+PLATFORM["EXTRA"]]
    files += [ROOT/"platform"/name for name in PLATFORM["LAUNCHERS"]]
    files += [ROOT/"data"/name for name in PLATFORM["DATA"]]
    files += sorted(item for item in (ROOT/"static").iterdir()
                    if item.suffix in PLATFORM["ASSETS"]
                    and (item.suffix != ".png" or item.name.startswith("icon-")))
    for file in files:
        if not file.is_file() or file.is_symlink():
            raise ValueError(file)
    return files


def put(out, name, data, mode=0o644):
    entry = tarfile.TarInfo("PaperTrade/"+name)
    entry.mode = mode
    entry.size = len(data)
    out.addfile(entry,io.BytesIO(data))


def desktop(folder, record):
    runtime = verified(folder, record)
    target = TARGETS[record["target"]]
    final = DEST / distribution.FILES[target]
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        output = Path(tmp)/final.name
        with tarfile.open(output,"w:gz",compresslevel=5) as out:
            for path in sources():
                script = path.suffix in (".sh",".command")
                content = path.read_bytes()
                if script:
                    content = content.replace(b"\r\n",b"\n")
                put(out,path.relative_to(ROOT).as_posix(),content,0o755 if script else 0o644)
            with tarfile.open(runtime,"r:gz") as src:
                for entry in src:
                    path = PurePosixPath(entry.name)
                    if (path.parts[:1]!=("python",) or ".." in path.parts
                            or not (entry.isfile() or entry.isdir() or entry.issym())):
                        raise ValueError(entry.name)
                    if entry.issym():
                        dest = posixpath.normpath(posixpath.join(str(path.parent),entry.linkname))
                        if not dest.startswith("python/"):
                            raise ValueError(entry.linkname)
                    payload = src.extractfile(entry) if entry.isfile() else None
                    entry.name="PaperTrade/runtime/"+str(path)
                    entry.uid=entry.gid=0
                    entry.uname=entry.gname=""
                    entry.mode &= 0o755
                    entry.pax_headers = {}
                    out.addfile(entry,payload)
            for notice in LOCK["license_records"]:
                path = verified(folder,notice)
                put(out,"runtime/python/"+notice["filename"],path.read_bytes())
            put(out,"runtime/python/licenses/runtime-lock.json",(ROOT/"runtime-lock.json").read_bytes())
        with tarfile.open(output) as archive:
            members={m.name:m for m in archive}
            for path in sources():
                key="PaperTrade/"+path.relative_to(ROOT).as_posix()
                entry=members[key]
                expected=path.read_bytes()
                if path.suffix in (".command",".sh"):
                    assert entry.mode&0o111
                    expected=expected.replace(b"\r\n",b"\n")
                assert archive.extractfile(entry).read()==expected
            prefix="PaperTrade/runtime/python/"
            assert members[prefix+"bin/python3"].linkname=="python3.13"
            exe=members[prefix+"bin/python3.13"]
            assert exe.mode & 0o111
            binary=archive.extractfile(exe).read(24)
            if target.startswith("linux"):
                assert binary[:4]==b"\x7fELF" and int.from_bytes(binary[18:20],"little")==(
                    183 if target.endswith("arm64") else 62)
            else:
                assert binary[:4]==b"\xcf\xfa\xed\xfe" and binary[4]==(12 if target.endswith("arm64") else 7)
            assert all("PaperTrade/local/" not in k for k in members)
        output.replace(final)
    print("已验证",final.name,final.stat().st_size,flush=True)


def assemble():
    if len(distribution.catalog())!=len(distribution.FILES):
        raise ValueError("请先完成所有桌面安装包")
    files=[DEST/name for name in distribution.FILES.values()]
    (DEST/"SHA256SUMS").write_text("".join(digest(f)+"  "+f.name+"\n" for f in files),
                                  encoding="ascii",newline="\n")
    hub=ROOT/"安装中心.html"
    hub.write_bytes(distribution.landing(standalone=True))
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        # Distribution bundle with a static, double-clickable local HTML page.
        portable=Path(tmp)/"Tide-Private-Installers.zip"
        content=[hub,ROOT/"INSTALL.md",DEST/"SHA256SUMS",*files]
        content += [ROOT/"static"/f for f in ("install.js","install.css","pwa.js","app.webmanifest",
                     "logo.svg","icon-180.png","icon-192.png","icon-512.png","icon-maskable.png")]
        with zipfile.ZipFile(portable,"w",zipfile.ZIP_STORED) as archive:
            for file in content:
                archive.write(file,"Tide/"+file.relative_to(ROOT).as_posix())
        with zipfile.ZipFile(portable) as archive:
            assert not archive.testzip()
        portable.replace(ROOT.parent/portable.name)
        # Editable Windows portable project, explicitly excluding personal files.
        source=Path(tmp)/"PaperTrade-Windows.zip"
        included=sources()+[ROOT/f for f in (
            ".gitignore","Tide.exe","Tide.ico","runtime-lock.json","build_release.py","build_windows.py",
            "desktop.py","windows_install.py","classroom_signing.py","personal_build.py","start.cmd","start-agent.cmd","打开安装页.cmd",
            "data/refresh.py")]
        included+=sorted((ROOT/"tests").glob("test_*.py"))
        included+=sorted((ROOT/"tests").glob("test_*.js"))
        included.append(ROOT/"tests"/"web_ticket_fixture.js")
        included+=sorted(ROOT.glob("native_*.py"))+[ROOT/"desktop_window.pyw",ROOT/"requirements-desktop.txt"]
        with zipfile.ZipFile(source,"w",zipfile.ZIP_DEFLATED,compresslevel=5) as archive:
            for file in included:
                archive.write(file,"PaperTrade/"+file.relative_to(ROOT).as_posix())
        with zipfile.ZipFile(source) as archive:
            assert not archive.testzip()
            assert not any(n.startswith("PaperTrade/local/") for n in archive.namelist())
        source.replace(ROOT.parent/source.name)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtimes",type=Path,help="Verified archives and licenses folder")
    parser.add_argument("--only-unix",action="store_true")
    args=parser.parse_args()
    DEST.mkdir(exist_ok=True)
    if args.runtimes:
        for record in LOCK["files"]:
            desktop(args.runtimes,record)
    if not args.only_unix:
        assemble()
