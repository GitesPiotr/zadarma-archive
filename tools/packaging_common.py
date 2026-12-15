from __future__ import annotations
import hashlib, json, os, stat, zipfile
from pathlib import Path, PurePosixPath

PLATFORMS = {
    "windows-x64": ("Windows-x64","Zadarma Archive/Zadarma Archive.exe"),
    "macos-intel": ("macOS-Intel","Zadarma Archive.app/Contents/MacOS/Zadarma Archive"),
    "macos-arm64": ("macOS-Apple-Silicon","Zadarma Archive.app/Contents/MacOS/Zadarma Archive"),
}

def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()

def validate_member(name):
    if not name or "\\" in name or name.startswith("/") or ":" in name or any(x in (".","..") for x in name.rstrip("/").split("/")):
        raise ValueError(f"Unsafe archive member: {name!r}")
    return name

def copy_zip_member(source, info, target):
    """Preserve ZIP external attributes (POSIX modes and symlink type) and contents."""
    validate_member(info.filename)
    # Copy the ZipInfo to avoid mutation of the source archive's own metadata.
    import copy
    out=copy.copy(info)
    with source.open(info) as inp, target.open(out,"w",force_zip64=info.file_size>=2**31) as dst:
        import shutil
        shutil.copyfileobj(inp,dst,1024*1024)

def validate_platform_zip(path,target):
    folder,exe=PLATFORMS[target]
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(set(names))!=len(names):raise ValueError("Duplicate members in platform ZIP")
        for name in names:
            validate_member(name)
            if not (name==folder+"/" or name.startswith(folder+"/") or
                    name=="__MACOSX/" or name=="__MACOSX/"+folder+"/" or
                    name.startswith("__MACOSX/"+folder+"/") or name=="__MACOSX/._"+folder):
                raise ValueError(f"Unexpected member {name}")
        info=z.getinfo(folder+"/"+exe)
        if target.startswith("macos") and not ((info.external_attr>>16)&stat.S_IXUSR):
            raise ValueError("macOS executable flag missing")
        if z.testzip() is not None:raise ValueError("Corrupt platform ZIP")
        if not info.file_size:raise ValueError("Missing or empty executable")
