#!/usr/bin/env python3
"""Build frontend/preview/uipam_samples.js: the evidence and presenter scenes the Universal IPAM story shows in the
Demo Center preview. Every sample is produced by the real kit (integrations/uipam), offline:

  live      the live run report from December 2026 (fixtures/live_report_2026-12.md), imported. Nothing was read
            back, so nothing in it can be confirmed.
  rehearsal a full seed (chapters 1-8 and P, next available on) against the kit's local mock. Labeled rehearsal.
  verified  the same rehearsal relabeled as a tenant run, to show how the page looks once a lab run has been
            verified and the UI checks attested. SAMPLE ONLY: the preview says so on screen.

Usage: python scripts/build_uipam_preview_data.py   (then python scripts/build_preview.py)
"""
import contextlib, io, json, os, re, sys, tempfile, threading
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
kit = repo / "integrations" / "uipam"
sys.path.insert(0, str(kit))
import mock_csp                       # noqa: E402
import uipam_federation_demo as demo  # noqa: E402

TAG = "a1b2c3"                        # the preview deployment's short id (demo-20261204-101500-a1b2c3)
KEEP = ("sid", "use_case", "desc", "expect", "provenance", "outcome", "status", "http", "message", "readback", "note")


def cli(argv, env):
    demo.RUN = {}; demo.CTX.clear(); demo.HTTP_LOG.clear(); demo.G.update(network=True, writes=False, dry=False)
    old = {k: os.environ.get(k) for k in env}; os.environ.update(env)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf): demo.main(argv)
    finally:
        for k, v in old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
    return buf.getvalue()


def export(run, label, note, attest):
    ev = demo.Ev(run, attest)
    beats = []
    for sc in demo.scenes(ev):
        for b in sc["beats"]:
            beats.append({k: b[k] for k in ("id", "title", "say", "show", "must", "fallback", "value", "data", "refused", "ui", "transition", "extra")} | {"scene": sc["id"]})
    scenes = [{"id": sc["id"], "title": sc["title"], "minutes": sc["minutes"]} for sc in demo.scenes(ev)]
    return {"label": label, "note": note, "run": {k: run.get(k) for k in ("run_id", "environment", "mode", "tenant_host", "created_at", "tool_version", "chapters")},
            "legacy": run.get("legacy"), "facts": run.get("facts", {}), "steps": [{k: s.get(k) for k in KEEP} for s in run["steps"]],
            "findings": [{"kind": k, "text": t} for k, t in demo.reconcile(run)], "ui_checks": run.get("ui_checks", []),
            "scenes": scenes, "beats": beats, "attest": attest, "prefix": demo.PREFIX,
            "created": len(run.get("created", [])), "fixtures": dict(demo.FX)}


def main():
    out = {}
    demo.set_prefix("")
    run = demo.parse_legacy_report((kit / "fixtures" / "live_report_2026-12.md").read_text(encoding="utf-8"))
    out["live"] = export(run, "Imported live report (Dec 2026)", "The last live lab run, imported. 24 of 27 at the time; re-judged by message to 23 of 27. Nothing was read back, so nothing is confirmed.", {})

    srv = mock_csp.serve(0); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # Two projected (non-demo) spaces with a shared prefix, so chapter P has something to report.
        for i, nm in (("ipam/ip_space/p1", "acme-west-sdwan"), ("ipam/ip_space/p2", "acme-east-fw")):
            mock_csp.DB[i] = {"id": i, "name": nm, "_k": "ip_space", "default_realms": []}
            mock_csp.DB[i + "-n"] = {"id": i + "-n", "_k": "subnet", "address": "10.17.0.0", "cidr": 16, "space": i, "name": "wan"}
        with tempfile.TemporaryDirectory() as tmp:
            env = {"CSP_URL": f"http://127.0.0.1:{srv.server_address[1]}", "CSP_API_KEY": "preview", "DEMO_OUT": tmp, "MOCK_ASSOC_DELAY": "0.3"}
            text = cli(["run", "--yes", "--chapters", "P,1,2,3,4,5,6,7,8,F", "--next-available", "--dhcp-host", "nios-x-lab", "--prefix-tag", TAG,
                        "--readback-wait", "5", "--readback-interval", "0.3"], env)
            rid = re.search(r"Run id: (\S+)", text).group(1)
            run = json.loads((Path(tmp) / f"evidence_{rid}.json").read_text(encoding="utf-8"))
    finally:
        srv.shutdown(); srv.server_close()
    out["rehearsal"] = export(run, "Rehearsal on the local mock", "A full seed against the kit's offline mock. It rehearses the flow and proves nothing about the product.", {})
    run = dict(run, environment="tenant", tenant_host="csp.eu.infoblox.com")
    att = {"ui_verified": ["ui.s1.drill", "ui.s1.repeated_prefix_distinct", "ui.s2.corp_tree", "ui.s2.guardrail", "ui.s2.reuse_no_indicator", "ui.s3.reserved_attempt", "ui.s4.two_realms"], "leases_confirmed": False}
    out["verified"] = export(run, "Verified lab run (sample)", "SAMPLE: the rehearsal relabeled as a tenant run with some UI checks attested, to show the confirmed state. Not a real run.", att)
    out["ui_ids"] = demo.all_ui_ids()
    out["recipes"] = [{"question": q, "filter": f, "support": h} for q, f, h in demo.RECIPES]
    demo.set_prefix("")
    js = "/* GENERATED by scripts/build_uipam_preview_data.py from integrations/uipam. PREVIEW SAMPLE DATA ONLY. */\nwindow.UIPAM_SAMPLES = " + json.dumps(out, indent=None, separators=(",", ":")) + ";\n"
    assert "</script" not in js.lower()
    dst = repo / "frontend" / "preview" / "uipam_samples.js"
    dst.write_text(js, encoding="utf-8", newline="\n")
    print(f"{dst.relative_to(repo)} ({dst.stat().st_size // 1024} KB): " + ", ".join(f"{k} {len(v['steps'])} steps" for k, v in out.items() if isinstance(v, dict) and "steps" in v))


if __name__ == "__main__":
    main()
