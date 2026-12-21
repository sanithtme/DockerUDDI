#!/usr/bin/env python3
"""Offline tests. They use fixture files and a loopback mock server. They never touch a real tenant."""
import contextlib, io, json, os, re, shutil, sys, tempfile, threading, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import mock_csp, uipam_federation_demo as demo

FIX = os.path.join(HERE, "fixtures", "legacy_report_reconstructed.md")

def reset_mock():
    mock_csp.DB.clear(); mock_csp.DB["dhcp/host/seed1"] = {"id": "dhcp/host/seed1", "name": "nios-x-lab", "_k": "dhcp_host"}; mock_csp.LOG.clear()

def run_cli(argv, env=None):
    demo.RUN = {}; demo.CTX.clear(); demo.HTTP_LOG.clear(); demo.G.update(network=True, writes=False, dry=False)
    buf = io.StringIO()
    old = {k: os.environ.get(k) for k in (env or {})}; os.environ.update(env or {})
    try:
        with contextlib.redirect_stdout(buf): demo.main(argv)
    finally:
        for k, v in old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
    return buf.getvalue()

class Base(unittest.TestCase):
    maxDiff = None
    @classmethod
    def setUpClass(cls):
        cls.srv = mock_csp.serve(0); cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.tmp = tempfile.mkdtemp()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); cls.srv.server_close(); shutil.rmtree(cls.tmp, ignore_errors=True)
    def setUp(self):
        reset_mock(); self.out = tempfile.mkdtemp(dir=self.tmp)
        self.env = {"CSP_URL": f"http://127.0.0.1:{self.port}", "CSP_API_KEY": "k", "DEMO_OUT": self.out, "MOCK_ASSOC_DELAY": "0.3"}
    def seed(self, chapters, extra=()):
        text = run_cli(["run", "--yes", "--chapters", chapters, "--readback-wait", "6", "--readback-interval", "0.3", *extra], self.env)
        m = re.search(r"Run id: (\S+)", text); self.assertTrue(m, text[-400:]); return m.group(1), text
    def evidence(self, run_id):
        with open(os.path.join(self.out, f"evidence_{run_id}.json")) as f: return json.load(f)

class PresenterOffline(Base):
    def test_presenter_makes_no_network_call_and_takes_no_write_path(self):
        real = urllib.request.urlopen
        def boom(*a, **k): raise AssertionError("presenter mode touched the network")
        urllib.request.urlopen = boom
        orig_http = demo.http
        demo.http = lambda *a, **k: (_ for _ in ()).throw(AssertionError("presenter mode called http()"))
        try:
            text = run_cli(["run", "--mode", "presenter", "--report", FIX, "--out", "-"], self.env)
        finally:
            urllib.request.urlopen = real; demo.http = orig_http
        self.assertIn("Universal IPAM demo: presenter script", text)
        self.assertEqual(mock_csp.LOG, []); self.assertEqual(demo.HTTP_LOG, [])

    def test_guards_block_calls_in_offline_and_verify_modes(self):
        demo.G.update(network=False, writes=False, dry=False)
        with self.assertRaises(RuntimeError): demo.http("GET", "/x")
        demo.G.update(network=True, writes=False, dry=False)
        for m in ("POST", "PATCH", "DELETE"):
            with self.assertRaises(RuntimeError): demo.http(m, "/x", {})

    def test_report_mode_is_offline_too(self):
        urllib.request.urlopen, real = (lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))), urllib.request.urlopen
        try: text = run_cli(["run", "--mode", "report", "--report", FIX, "--out", "-"], self.env)
        finally: urllib.request.urlopen = real
        self.assertIn("Operator verification report", text); self.assertEqual(mock_csp.LOG, [])

class CustomerText(Base):
    def render(self):
        with open(FIX) as f: return demo.render_presenter(demo.parse_legacy_report(f.read()), {})
    def test_no_transport_codes_or_assertions_in_customer_text(self):
        t = self.render()
        self.assertTrue(demo.say_clean(t)); self.assertNotRegex(t, r"HTTP\s*\d{3}"); self.assertNotIn("MATCH", t); self.assertNotIn("DIFFERS", t); self.assertNotRegex(t, r"\b(24|23) of 27\b")
    def test_every_beat_has_four_fields_and_short_say(self):
        with open(FIX) as f: ev = demo.Ev(demo.parse_legacy_report(f.read()))
        scs = demo.scenes(ev)
        for sc in scs:
            for b in sc["beats"]:
                sents = [x for t in b["say"] for x in re.split(r"(?<=[.?!])\s+", t.strip()) if x]
                self.assertTrue(2 <= len(sents) <= 4, (b["id"], len(sents)))
                self.assertTrue(all(len(x.split()) <= 30 for x in sents), (b["id"], max(len(x.split()) for x in sents)))
                for f in ("show", "must", "fallback", "value"): self.assertTrue(b[f].strip(), (b["id"], f))
        for sc in scs[:-1]: self.assertTrue(sc["beats"][-1].get("transition"), sc["id"])
    def test_opening_question_and_close_are_present(self):
        t = self.render()
        self.assertIn("can we answer who owns this prefix, whether it conflicts, and what we can safely allocate?", t)
        self.assertIn("We found the network in its source context, checked it against the shared plan, decided who could allocate it", t)
        self.assertIn("No quantified savings are claimed.", t)
    def test_cidrs_are_proof_points_not_titles(self):
        for line in self.render().splitlines():
            if line.startswith("## ") or line.startswith("### "): self.assertNotRegex(line, r"\d+\.\d+\.\d+\.\d+/\d+", line)

class ReconstructedReport(Base):
    def setUp(self):
        super().setUp()
        with open(FIX) as f: self.run = demo.parse_legacy_report(f.read())
        self.f = demo.reconcile(self.run)
    def test_summary_is_an_operator_finding_and_is_rejudged(self):
        self.assertEqual(self.run["legacy"]["summary"], "24 of 27"); self.assertEqual(len(self.run["steps"]), 27)
        self.assertTrue(any("24 of 27" in t and "re-judged" in t.lower() for _, t in self.f))
        self.assertEqual(self.run["steps"][12]["status"], "failed")     # the 'body is not allowed' refusal was a wrong-reason match
    def test_nothing_imported_is_better_than_request_accepted(self):
        self.assertTrue(all(demo.STATUS_RANK[s["status"]] <= 1 for s in self.run["steps"]))
    def test_reserved_annotations_are_reconciled(self):
        self.assertTrue(any(k == "reconciled" and "Reserved block" in t and "supersedes" in t for k, t in self.f))
    def test_association_202_is_accepted_not_complete(self):
        s = next(x for x in self.run["steps"] if x["sid"] == "u7.legacy_assoc_plant"); self.assertEqual(s["http"], 202); self.assertEqual(s["status"], "request accepted")
        self.assertTrue(any(k == "pending" and "ACCEPTED, not completed" in t for k, t in self.f))
    def test_next_available_and_federated_block_findings(self):
        txt = " ".join(t for _, t in self.f); self.assertIn("body is not allowed", txt); self.assertIn("exact prefix already had a delegation", txt)
    def test_missing_dhcp_host_and_leases_fall_back(self):
        self.assertTrue(any(k == "fallback" and "Live utilization is not staged" in t for k, t in self.f))
        t = demo.render_presenter(self.run, {}); self.assertIn("live leases are not staged", t); self.assertNotIn("`[CONFIRMED THIS RUN]`", t)
    def test_report_flags_everything_as_not_verified_in_presenter(self):
        t = demo.render_presenter(self.run, {}); self.assertIn("NOT VERIFIED THIS RUN: USE FALLBACK", t)

class SeedVerifyCleanup(Base):
    def test_default_is_a_dry_run_and_writes_nothing(self):
        text = run_cli(["run", "--chapters", "1,2"], self.env)
        self.assertIn("DRY RUN", text); self.assertFalse([m for m, _ in mock_csp.LOG if m != "GET"]); self.assertEqual(os.listdir(self.out), [])
    def test_seed_records_read_back_and_verify_is_get_only(self):
        rid_, _ = self.seed("1,2,3,4,7")
        ev = self.evidence(rid_); st = {s["sid"]: s for s in ev["steps"]}
        self.assertEqual(st["u1.west_lan"]["status"], "read-back confirmed"); self.assertEqual(st["u2.east_dup"]["outcome"], "refused"); self.assertEqual(st["u2.east_dup"]["status"], "read-back confirmed")
        self.assertEqual(st["u7.assoc_corp"]["http"], 202); self.assertEqual(st["u7.assoc_corp"]["status"], "read-back confirmed")
        n = len(mock_csp.LOG)
        run_cli(["run", "--mode", "verify", "--run", rid_, "--readback-wait", "1", "--readback-interval", "0.2"], self.env)
        self.assertTrue(all(m == "GET" for m, _ in mock_csp.LOG[n:]), [x for x in mock_csp.LOG[n:] if x[0] != "GET"]); self.assertGreater(len(mock_csp.LOG), n)
    def test_association_that_is_still_pending_is_not_proof(self):
        self.env["MOCK_ASSOC_DELAY"] = "30"
        rid_, _ = self.seed("7", ["--readback-wait", "0.6"]); ev = self.evidence(rid_)
        a = next(s for s in ev["steps"] if s["sid"] == "u7.assoc_corp")
        self.assertEqual(a["http"], 202); self.assertEqual(a["status"], "request accepted"); self.assertIn("pending", a["readback"])
        ev["environment"] = "tenant"
        self.assertIn("NOT VERIFIED THIS RUN", demo.render_presenter(ev, {"ui_verified": ["ui.s4.assessment_indicator"]}).split("### 2.2")[1].split("### 2.3")[0])
    def test_wrong_reason_refusal_is_a_failure(self):
        demo.RUN = {"run_id": "t", "steps": [], "ui_checks": [], "created": [], "facts": {}}; demo.G.update(network=True, writes=False, dry=False)
        demo.CUR.update({"n": "5", "uc": "x", "story": "y"})
        demo.run_step("u5.x", "refusal for the wrong reason", lambda: (400, {"error": [{"message": "body is not allowed"}]}), "refused", "hypothesis", needle="Federated")
        r = demo.RUN["steps"][-1]; self.assertEqual(r["status"], "failed"); self.assertFalse(r["met"]); self.assertIn("DIFFERENT reason", r["note"])
    def test_reserved_outcome_is_recorded_not_assumed(self):
        rid_, _ = self.seed("4"); ev = self.evidence(rid_); r = next(s for s in ev["steps"] if s["sid"] == "u4.inside")
        self.assertEqual(r["expect"], "observe"); self.assertEqual(r["outcome"], "refused")
        self.assertTrue(any("REFUSED" in t for k, t in demo.reconcile(ev) if k == "reconciled"))
        ev["environment"] = "tenant"; self.assertIn("refused in this lab", demo.render_presenter(ev, {}))
    def test_federated_block_first_fixture_and_candidate_call(self):
        rid_, _ = self.seed("5", ["--next-available"]); ev = self.evidence(rid_); st = {s["sid"]: s for s in ev["steps"]}
        order = [s["sid"] for s in ev["steps"]]; self.assertLess(order.index("u5.supply"), order.index("u5.parent_fed"))
        self.assertEqual(st["u5.prereq_fed"]["status"], "read-back confirmed"); self.assertEqual(st["u5.prereq_nofed"]["status"], "read-back confirmed")
        self.assertEqual(st["u5.na_syntax"]["status"], "read-back confirmed"); self.assertEqual(st["u5.na_nofed"]["outcome"], "refused")
        self.assertTrue(all(not (m == "POST" and p.endswith("nextavailableaddressblock")) for m, p in mock_csp.LOG))
    def test_next_available_is_optional_and_off_by_default(self):
        rid_, _ = self.seed("5"); ev = self.evidence(rid_)
        self.assertEqual(ev["facts"]["next_available"], "not run"); self.assertFalse([s for s in ev["steps"] if s["sid"].startswith("u5.na_")])
    def test_cleanup_is_gated_scoped_and_checks_ownership(self):
        rid_, _ = self.seed("1,2")
        # a customer object the demo must never touch, and one demo object that was renamed behind our back
        cust = "ipam/ip_space/customer-1"; mock_csp.DB[cust] = {"id": cust, "name": "Customer-Prod", "_k": "ip_space", "tags": {}}
        ev = self.evidence(rid_); victim = next(c for c in ev["created"] if c["kind"] == "subnet" and c["name"] == "u1-east-lan"); mock_csp.DB[victim["id"]]["name"] = "renamed-by-someone"
        n = len(mock_csp.LOG)
        run_cli(["cleanup", "--run", rid_], self.env); self.assertFalse([m for m, _ in mock_csp.LOG[n:] if m == "DELETE"])
        run_cli(["cleanup", "--run", rid_, "--yes", "--approve-cleanup", "WRONG"], self.env); self.assertFalse([m for m, _ in mock_csp.LOG[n:] if m == "DELETE"])
        text = run_cli(["cleanup", "--run", rid_, "--yes", "--approve-cleanup", rid_], self.env)
        self.assertIn(cust, mock_csp.DB); self.assertIn(victim["id"], mock_csp.DB); self.assertIn("SKIPPED", text)
        names = [o.get("name", "") for o in mock_csp.DB.values()]
        self.assertNotIn("DEMO-Corp", names); self.assertNotIn("u1-west-lan", names); self.assertIn("renamed-by-someone", names)
    def test_mock_evidence_is_never_presented_as_confirmed(self):
        rid_, _ = self.seed("1,2,3"); ev = self.evidence(rid_); self.assertEqual(ev["environment"], "mock")
        t = demo.render_presenter(ev, {"ui_verified": demo.all_ui_ids()}); self.assertIn("`[REHEARSAL DATA ONLY]`", t); self.assertNotIn("`[CONFIRMED THIS RUN]`", t)
    def test_confirmed_path_needs_data_and_attestation(self):
        rid_, _ = self.seed("1,2,3"); ev = self.evidence(rid_); ev["environment"] = "tenant"        # relabeled on purpose to test the logic
        part = lambda t: t.split("### 2.4")[1].split("### 3.1")[0]
        self.assertIn("UI CHECK REQUIRED", part(demo.render_presenter(ev, {})))
        self.assertIn("CONFIRMED THIS RUN", part(demo.render_presenter(ev, {"ui_verified": ["ui.s2.reuse_no_indicator"]})))
    def test_leases_are_never_counted_without_attestation(self):
        rid_, _ = self.seed("8", ["--dhcp-host", "nios-x-lab"]); ev = self.evidence(rid_); ev["environment"] = "tenant"
        self.assertEqual(ev["facts"]["leases"], "not confirmed"); self.assertIn("live leases are not staged", demo.render_presenter(ev, {}))
        t = demo.render_presenter(ev, {"leases_confirmed": True, "ui_verified": ["ui.s5.leases"]}); self.assertIn("served by an authorized lab server and confirmed", t)
    def test_dhcp_traffic_is_opt_in(self):
        self.seed("8"); self.assertFalse([1 for m, p in mock_csp.LOG if "lease" in p])

class DemoCenterIntegration(Base):
    """v3.1: per-deployment names, reservation cleanup, scene 1 from the tenant's own projected report."""
    def tearDown(self): demo.set_prefix("")
    def test_prefix_tag_names_every_container_and_the_script(self):
        rid_, _ = self.seed("1,2", ["--prefix-tag", "a1b2c3"])
        names = {o.get("name") for o in mock_csp.DB.values()}
        self.assertTrue({"DEMO-a1b2c3-Corp", "DEMO-a1b2c3-West", "DEMO-a1b2c3-Lab"} <= names); self.assertNotIn("DEMO-Corp", names)
        ev = self.evidence(rid_); ev["environment"] = "tenant"
        t = demo.render_presenter(ev, {})
        self.assertIn("DEMO-a1b2c3-West", t); self.assertNotRegex(t, r"\bDEMO-(Corp|West|East|Lab)\b")
    def test_two_deployments_in_one_tenant_do_not_collide(self):
        a, _ = self.seed("1", ["--prefix-tag", "aaa111"]); b, _ = self.seed("1", ["--prefix-tag", "bbb222"])
        self.assertEqual({s["status"] for s in self.evidence(b)["steps"]}, {"read-back confirmed"})
    def test_reservation_is_cleaned_up(self):
        rid_, _ = self.seed("8")
        res = next(c for c in self.evidence(rid_)["created"] if c["kind"] == "address"); self.assertEqual(res["name"], "u8-reserved")
        text = run_cli(["cleanup", "--run", rid_, "--yes", "--approve-cleanup", rid_], self.env)
        self.assertNotIn(res["id"], mock_csp.DB); self.assertNotIn("SKIPPED", text)
    def test_scene_one_uses_the_projected_report_or_speaks_generally(self):
        with open(FIX) as f: run = demo.parse_legacy_report(f.read())
        t = demo.render_presenter(run, {})
        self.assertNotIn("FortiManager", t); self.assertNotIn("10.17.0.0/16", t); self.assertIn("A prefix can show up in more than one source.", t)
        run["facts"]["projected"] = {"duplicates": [{"prefix": "172.16.4.0/22", "distinct": True, "spaces": [{"name": "site-a", "id": "1"}, {"name": "site-b", "id": "2"}]}]}
        t = demo.render_presenter(run, {}); self.assertIn("Notice that 172.16.4.0/22 appears in more than one IP space.", t); self.assertIn("site-a, site-b", t)

class Removed(Base):
    def test_attach_and_unmerge_are_gone(self):
        for argv in (["run", "--attach", "x"], ["unmerge"]):
            with self.assertRaises(SystemExit): run_cli(argv, self.env)

if __name__ == "__main__":
    unittest.main(verbosity=2)
