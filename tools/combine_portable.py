"""Merge already tested per-platform ZIP files without extracting/repacking symlinks."""
from __future__ import annotations
import argparse,json,sys,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from portable_support import VERSION
from packaging_common import PLATFORMS,digest,copy_zip_member,validate_platform_zip

def combine(inputs,output):
    inputs=Path(inputs);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    paths={};reports={}
    for target in PLATFORMS:
        manifests=list(inputs.rglob(f"BUILD_{target}.json"))
        if len(manifests)!=1:raise ValueError(f"Expected exactly one manifest for {target}, found {len(manifests)}")
        p=manifests[0];data=json.loads(p.read_text(encoding="utf-8"))
        if data.get("status")!="PASS" or not data.get("frozen") or data.get("version")!=VERSION or data.get("target")!=target:
            raise ValueError(f"Unverified or incompatible build: {target}")
        if data["filename"]!=f"Zadarma_Archive_{VERSION}_{target}.zip":raise ValueError("Unexpected filename")
        z=p.parent/data["filename"]
        if digest(z)!=data["sha256"]:raise ValueError(f"SHA256 mismatch: {target}")
        validate_platform_zip(z,target)
        paths[target]=z;reports[target]=data
    commits={r["commit"] for r in reports.values()}
    if len(commits)!=1:raise ValueError("Builds are from different commits")
    archive=output/f"Zadarma_Archive_{VERSION}_Portable.zip";tmp=archive.with_suffix(".part")
    if archive.exists() or tmp.exists():raise ValueError("Output already exists")
    seen=set()
    try:
        with zipfile.ZipFile(tmp,"w",zipfile.ZIP_DEFLATED,compresslevel=5,allowZip64=True) as out:
            out.write(ROOT/"INSTRUKCJA_URUCHOMIENIA.txt","INSTRUKCJA.txt")
            out.writestr("BUILD_REPORT.json",json.dumps(reports,ensure_ascii=False,indent=2))
            seen.update(("INSTRUKCJA.txt","BUILD_REPORT.json"))
            for target,p in paths.items():
                with zipfile.ZipFile(p) as z:
                    for info in z.infolist():
                        if info.filename in seen:
                            if info.is_dir():continue
                            raise ValueError(f"Duplicate file: {info.filename}")
                        copy_zip_member(z,info,out);seen.add(info.filename)
        # Verify that bytes and permission metadata are identical before publication.
        with zipfile.ZipFile(tmp) as out:
            if out.testzip():raise ValueError("Corrupt combined ZIP")
            for p in paths.values():
                with zipfile.ZipFile(p) as z:
                    for info in z.infolist():
                        if info.is_dir():continue
                        merged=out.getinfo(info.filename)
                        if (merged.CRC,merged.file_size,merged.external_attr,merged.create_system)!=(info.CRC,info.file_size,info.external_attr,info.create_system):
                            raise ValueError(f"Metadata/content mismatch: {info.filename}")
        tmp.replace(archive)
        (output/"SHA256SUMS.txt").write_text(f"{digest(archive)}  {archive.name}\n",encoding="ascii")
        return archive
    finally:tmp.unlink(missing_ok=True)

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--inputs",required=True);p.add_argument("--output",required=True)
    a=p.parse_args();print("PASS:",combine(a.inputs,a.output))
