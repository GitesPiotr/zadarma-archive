"""Smoke test, invoked explicitly by a builder; offline and temporary only."""
from __future__ import annotations
import json, platform, sys, tempfile, traceback, zipfile
from pathlib import Path
from datetime import date
from decimal import Decimal
import tkinter as tk
from core import WARSAW, Client
from portable_support import VERSION, ROOT, tls_context
from dashboard import build_dashboard, preview_dashboard
from reports import REPORTS, make_reports, write_xlsx

def run_selftest(result_path, app_class):
    result = {"version": VERSION, "system": platform.system(), "architecture": platform.machine(),
              "frozen": bool(getattr(sys, "frozen", False)), "status": "FAIL", "checks": []}
    root = None
    try:
        # Fixtures do not contact Zadarma. Check time zone, TLS verification, report output.
        assert (ROOT / "Warsaw.tzif").is_file(), "Missing bundled time zone"
        from datetime import datetime
        assert datetime(2026,1,1,tzinfo=WARSAW).utcoffset().total_seconds() == 3600
        assert datetime(2026,7,1,tzinfo=WARSAW).utcoffset().total_seconds() == 7200
        result["checks"].append("timezone")
        import ssl
        ctx = tls_context()
        assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
        assert ctx.cert_store_stats()["x509_ca"] > 0
        Client("offline-test-key", "offline-test-secret")
        result["checks"].append("TLS CA / hostname verification")
        with tempfile.TemporaryDirectory(prefix="zadarma-smoke-") as directory:
            folder = Path(directory)
            day = date(2026,1,7)
            rows = [{"call_id":"123.45","pbx_call_id":"out_smoke","destination":"48600100200",
                     "callstart":"2026-01-07 12:34:56","seconds":5,"is_recorded":True,
                     "disposition":"answered","_direction":"out"}]
            bills = [{"id":"1","callstart":"2026-01-07 12:34:56","currency":"PLN","billcost":Decimal("1.05")}]
            selected=set(REPORTS)
            sheets=make_reports(rows,bills,day,day,WARSAW,"Europe/Warsaw",selected)
            model=build_dashboard(rows,bills,day,day,WARSAW,selected,sheets,[])
            path=write_xlsx(folder/"report.xlsx",sheets,model)
            with zipfile.ZipFile(path) as archive:
                assert archive.testzip() is None
                assert "xl/charts/chart1.xml" in archive.namelist()
            result["checks"].append("XLSX / native charts")
            root=tk.Tk()
            errors=[]
            root.report_callback_exception=lambda exc,val,tb:errors.append(str(val))
            app=app_class(root,settings_file=folder/"settings.json")
            root.update_idletasks();root.update()
            assert len(app.tabs.tabs())==3
            # Verify that the actual GUI and dashboard can render using bundled Tcl/Tk.
            dlg=preview_dashboard(root,model)
            root.update_idletasks();root.update()
            assert dlg.winfo_exists() and not errors, "GUI callback error: " + "; ".join(errors)
            dlg.destroy()
            app.key.set("offline-test-key");app.secret.set("offline-test-secret")
            app.save_settings(silent=True)
            data=json.loads((folder/"settings.json").read_text(encoding="utf-8"))
            assert "offline-test-key" not in json.dumps(data) and "offline-test-secret" not in json.dumps(data)
            result["checks"].append("Tk main window / dashboard / settings without secrets")
        result["status"]="PASS"
    except Exception:
        result["error"]=traceback.format_exc(limit=5)
    finally:
        if root is not None:
            try:root.destroy()
            except tk.TclError:pass
        result_path.parent.mkdir(parents=True,exist_ok=True)
        result_path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return 0 if result["status"]=="PASS" else 1
