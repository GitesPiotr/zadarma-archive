"""Build the current OS, verify the extracted distributable, and emit it only on PASS."""
from __future__ import annotations
import argparse, importlib.metadata, json, os, platform, shutil, subprocess, sys, sysconfig, zipfile
from pathlib import Path
import tempfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from portable_support import VERSION
from packaging_common import PLATFORMS,digest,validate_platform_zip

def run(args, timeout=600, **kw):
    print("+", *map(str,args), flush=True)
    subprocess.run(list(map(str,args)),check=True,timeout=timeout,**kw)

def host_target():
    system=platform.system();arch=platform.machine().lower()
    if system=="Windows" and arch in ("amd64","x86_64"):return "windows-x64"
    if system=="Darwin" and arch=="x86_64":return "macos-intel"
    if system=="Darwin" and arch=="arm64":return "macos-arm64"
    raise SystemExit(f"Unsupported build host: {system} {arch}. Use native Windows/macOS runners.")

def collect_notices(dest):
    dest.mkdir(parents=True,exist_ok=True)
    # Notices from the installed distribution, not downloaded blindly.
    for name in ("pyinstaller","certifi","pyinstaller-hooks-contrib","altgraph","packaging","setuptools","pefile","macholib","pywin32-ctypes"):
        try: d=importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:continue
        for file in d.files or []:
            if not any(w in file.name.lower() for w in ("license","copying","notice","copyright")):continue
            f=Path(d.locate_file(file))
            if f.is_file() and f.stat().st_size<2_000_000:
                directory=dest/name
                directory.mkdir(exist_ok=True)
                shutil.copyfile(f,directory/file.name)
    base=Path(sys.base_prefix)
    candidates=[base/"LICENSE.txt",base/"LICENSE",Path(sysconfig.get_path("stdlib"))/"LICENSE.txt"]
    for p in candidates:
        if p.is_file():shutil.copyfile(p,dest/"Python-LICENSE.txt");break
    import tkinter as tk
    t=tk.Tcl()
    tcl=Path(t.eval("info library"))
    for parent in (tcl,tcl.parent,tcl.parent.parent):
        for f in parent.glob("license.terms"):
            if f.is_file():shutil.copyfile(f,dest/"Tcl-license.terms");break
    root=tk.Tk();root.withdraw()
    try:
        lib=Path(root.tk.eval("set tk_library"))
        for parent in (lib,lib.parent,lib.parent.parent):
            for f in parent.glob("license.terms"):
                if f.is_file():shutil.copyfile(f,dest/"Tk-license.terms");break
    finally:root.destroy()
    shutil.copyfile(ROOT/"THIRD_PARTY_NOTICES.txt",dest/"README.txt")

def windows_zip(source,dest):
    with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED,compresslevel=5,allowZip64=True) as z:
        for file in sorted(source.rglob("*")):
            z.write(file,file.relative_to(source.parent).as_posix())

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--target",choices=tuple(PLATFORMS),required=True)
    parser.add_argument("--output",type=Path,default=ROOT/"release")
    args=parser.parse_args()
    target=args.target
    if host_target()!=target:raise SystemExit(f"Architecture mismatch: expected {target}, actual {host_target()}")
    os.chdir(ROOT); output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    archive=output/f"Zadarma_Archive_{VERSION}_{target}.zip"
    manifest=output/f"BUILD_{target}.json"
    if archive.exists() or manifest.exists():raise SystemExit("Previous output exists; use a fresh --output directory.")
    # All regression tests must pass before packaging.
    run([sys.executable,"-m","unittest","discover","-v"],timeout=180)
    run([sys.executable,"-c","import tkinter as t; r=t.Tk(); r.withdraw(); r.update(); r.destroy()"],timeout=30)
    folder,relative_exe=PLATFORMS[target]
    with tempfile.TemporaryDirectory(prefix="za-build-") as tmp:
        tmp=Path(tmp);dist=tmp/"dist";work=tmp/"work"
        run([sys.executable,"-m","PyInstaller","--noconfirm","--clean","--distpath",dist,
             "--workpath",work,ROOT/"ZadarmaArchive.spec"],timeout=900)
        stage=tmp/"stage"/folder;stage.mkdir(parents=True)
        if target=="windows-x64":
            shutil.copytree(dist/"Zadarma Archive",stage/"Zadarma Archive",symlinks=True)
        else:
            run(["/usr/bin/ditto",dist/"Zadarma Archive.app",stage/"Zadarma Archive.app"])
            run(["/usr/bin/file",stage/relative_exe])
            from subprocess import check_output
            arch=check_output(["/usr/bin/lipo","-archs",str(stage/relative_exe)],text=True).strip()
            expected="x86_64" if target=="macos-intel" else "arm64"
            if arch.split()!=[expected]:raise RuntimeError(f"Expected {expected}, got {arch}")
            run(["/usr/bin/codesign","--verify","--deep","--strict",stage/"Zadarma Archive.app"])
        shutil.copyfile(ROOT/"INSTRUKCJA_URUCHOMIENIA.txt",stage/"INSTRUKCJA.txt")
        collect_notices(stage/"Licencje")
        candidate=tmp/"candidate.zip"
        if target=="windows-x64":windows_zip(stage,candidate)
        else:run(["/usr/bin/ditto","-c","-k","--sequesterRsrc","--keepParent",stage,candidate])
        validate_platform_zip(candidate,target)
        # Test extraction, not just the build directory (critical for .app symlinks).
        extracted=tmp/"extracted";extracted.mkdir()
        if target=="windows-x64":
            with zipfile.ZipFile(candidate) as z:z.extractall(extracted)
        else:
            run(["/usr/bin/ditto","-x","-k",candidate,extracted])
            run(["/usr/bin/codesign","--verify","--deep","--strict",extracted/folder/"Zadarma Archive.app"])
        executable=extracted/folder/relative_exe
        smoke=tmp/"smoke.json"
        # Run from outside the bundle, with no Python paths inherited from the build.
        env=os.environ.copy()
        for key in ("PYTHONPATH","PYTHONHOME","TCL_LIBRARY","TK_LIBRARY","SSL_CERT_FILE","SSL_CERT_DIR","VIRTUAL_ENV","CONDA_PREFIX","DYLD_LIBRARY_PATH","DYLD_FRAMEWORK_PATH","DYLD_FALLBACK_LIBRARY_PATH","DYLD_FALLBACK_FRAMEWORK_PATH"):
            env.pop(key,None)
        env["PATH"]=(str(Path(os.environ.get("SystemRoot","C:/Windows"))/"System32")+os.pathsep+os.environ.get("SystemRoot","C:/Windows")) if target=="windows-x64" else "/usr/bin:/bin:/usr/sbin:/sbin"
        try:
            run([executable,"--self-test",smoke],timeout=120,cwd=extracted,env=env)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
            if smoke.is_file():print("Smoke test result:",smoke.read_text(encoding="utf-8"),flush=True)
            raise
        report=json.loads(smoke.read_text(encoding="utf-8"))
        if report.get("status")!="PASS" or report.get("frozen") is not True:raise RuntimeError("Frozen smoke test failed: "+str(report))
        report.update({"target":target,"sha256":digest(candidate),"filename":archive.name,
                       "python":platform.python_version(),"pyinstaller":importlib.metadata.version("pyinstaller"),
                       "certifi":importlib.metadata.version("certifi"),"os_release":platform.release(),
                       "signing":"unsigned" if target=="windows-x64" else "ad hoc, not notarized",
                       "commit":os.environ.get("GITHUB_SHA","local")})
        # Final output only after regression tests, package validation and smoke PASS.
        shutil.copyfile(candidate,archive)
        manifest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print("PASS:",archive,manifest)

if __name__=="__main__":main()
