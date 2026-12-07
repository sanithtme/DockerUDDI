/* PREVIEW ONLY: an in-browser fake backend so the real Demo Center UI can be opened as a single HTML file.
   Sample data; nothing here talks to AWS or the Infoblox Portal. */
(function () {
  'use strict';
  const qs = new URLSearchParams(location.search);
  const SC = qs.get('scenario') || 'ready';
  const now = () => Date.now() / 1000;
  const DEP = 'demo-20261204-101500-a1b2c3';
  const iso = () => new Date().toISOString().replace(/\.\d+Z$/, 'Z');

  const CFG_LOCKED = ['infoblox.realm', 'infoblox.service_location', 'infoblox.endpoint_size', 'platform.aws_region', 'platform.client_instance_type',
    'platform.shared_vpc.cidr', 'platform.shared_vpc.client_subnet_cidr', 'platform.service_network_pool.cidr', 'platform.service_network_pool.prefix',
    'vpn.customer_gateway_asn', 'vpn.aws_bgp_asn'];
  const values = {
    'infoblox.realm': 'eu', 'infoblox.service_location': 'AWS Europe (Frankfurt)', 'infoblox.endpoint_size': 'S',
    'infoblox.provision_timeout_seconds': 900, 'infoblox.poll_interval_seconds': 20, 'platform.aws_region': 'eu-north-1', 'platform.client_instance_type': 't3.micro',
    'platform.shared_vpc.cidr': '10.10.0.0/16', 'platform.shared_vpc.client_subnet_cidr': '10.10.1.0/24', 'platform.service_network_pool.cidr': '10.20.0.0/16',
    'platform.service_network_pool.prefix': 24, 'vpn.customer_gateway_asn': 65500, 'vpn.aws_bgp_asn': 64512, 'services.dns_enabled': true, 'services.dhcp_enabled': true,
    'services.threat_defense_enabled': true, 'services.security_policy': 'Default Global Policy', 'telemetry_integration.dns_source_mode': 'spoof',
    'telemetry_integration.tide_limit': 100, 'telemetry_integration.max_assets': 500, 'telemetry_integration.dhcp.subnet': '10.40.0.0', 'telemetry_integration.dhcp.cidr': 24,
    'telemetry_integration.dhcp.range_start': '10.40.0.100', 'telemetry_integration.dhcp.range_end': '10.40.0.200',
    'telemetry_integration.dhcp.relay_agent_ip': null,
  };
  const REALMS = [{ realm: 'us', label: 'US', url: 'https://csp.infoblox.com' }, { realm: 'eu', label: 'EU', url: 'https://csp.eu.infoblox.com' },
    { realm: 'au', label: 'Sydney', url: 'https://csp.au.infoblox.com' }, { realm: 'stage', label: 'Stage', url: 'https://stage.csp.infoblox.com' }];
  const PORTAL = { realm: 'eu', label: 'EU', url: 'https://csp.eu.infoblox.com', pinned: 'eu', error: null };
  const fields = Object.fromEntries(Object.keys(values).map(k => [k, { locked: CFG_LOCKED.includes(k) }]));

  const CLEANUP_ENABLED = false;
  const PHASES = ['planned', 'csp-ready', 'aws-vpn-ready', 'client-ready', 'csp-tunnels-updated', 'ready'];
  function fullDeployment(phase) {
    const d = { deployment_id: DEP, phase, region: 'eu-north-1', vpc_id: 'vpc-0a1b2c3d4e5f60718', subnet_id: 'subnet-0123456789abcdef0', route_table_ids: ['rtb-0fedcba9876543210'],
      service_network: { cidr: '10.20.7.0/24', dns: '10.20.7.3', neighbours: ['10.20.7.4', '10.20.7.5'] }, tunnel_inside_cidrs: ['169.254.21.0/30', '169.254.22.0/30'],
      last_updated_at: iso(), created_at: '2026-12-04T10:15:00Z', portal_url: PORTAL.url };
    const i = PHASES.indexOf(phase === 'bgp-attention' ? 'csp-tunnels-updated' : phase);
    if (i >= 1) Object.assign(d, { service_ip: '10.20.7.3', pop_ips: ['3.120.15.22', '18.196.40.7'], csp_endpoint_name: `Infoblox-Sales-${DEP}-Endpoint` });
    if (i >= 2) Object.assign(d, { vgw_id: 'vgw-0123abcd4567ef890', customer_gateway_ids: ['cgw-0aa11bb22cc33dd44', 'cgw-0ee55ff66aa77bb88'],
      vpn_connection_ids: ['vpn-0123456789abcdef1', 'vpn-0fedcba987654321f'], aws_outside_ips: ['13.48.10.5', '16.170.2.99'] });
    if (i >= 3) d.client_instance_id = 'i-0abc123def4567890';
    if (i >= 5) d.vpn_telemetry = d.aws_outside_ips.map((ip, n) => ({ vpn: d.vpn_connection_ids[n], outside_ip: ip, status: 'UP', routes: 2, message: '2 BGP ROUTES', observed_at: iso() }));
    return d;
  }
  const checks = () => [
    ['Controller workspace', 'deployment', true, 'Isolated workspace for sanith'], ['Infoblox portal', 'deployment', true, 'EU · https://csp.eu.infoblox.com (pinned by installer)'], ['Infoblox authentication', 'deployment', true, 'Authenticated'],
    ['NIOS-XaaS', 'deployment', true, 'Available'], ['Threat Defense', 'deployment', true, 'Available'], ['DNS', 'deployment', true, 'Available'],
    ['DHCP / IPAM', 'deployment', true, 'Available'], ['Asset Insights', 'traffic', true, 'Available'],
    ['TIDE', 'traffic', false, "HTTP 403: access denied - the key's role, tenant access or entitlement does not allow this API"],
    ['Traffic helpers', 'traffic', true, 'Available: dras (DHCP) ok; ibdemo-dnssend (DNS spoof) ok'],
    ['AWS deployment access', 'deployment', true, 'Available'],
  ].map(([name, scope, ok, detail]) => ({ name, scope, ok, detail, action: `Verify ${name} entitlement/API access for this tenant` }));
  const readiness = () => ({ checked_at: now(), deployment_ready: true, traffic_ready: false, traffic_verified: false, checks: checks(),
    reconciliation: M.dep ? { state: 'verified', verified: true, detail: '2/2 recorded VPN connections found; Owned CSP endpoint found' } : { state: 'none', verified: true, detail: 'No local active deployment record' } });

  // ------------------------------------------------------------------ scenario state
  const M = { portal: SC === 'portal', ws: null, workspaces: [], install: null, authed: true, readiness: null, dep: null, plan: null, cleanup: null,
    data: null, job: null, deploySim: null, configExists: true };
  if (SC === 'portal') { M.authed = false; M.configExists = false; }
  else M.readiness = readiness();
  if (SC === 'ready') { M.dep = fullDeployment('ready'); M.data = { assets: 137, tide_domains: 100, tide_fetched_at: '2026-12-04T10:41:00Z' }; M.readiness = readiness(); }
  if (SC === 'plan') M.plan = { deployment_id: 'demo-20261204-120000-9f8e7d', service_network: { cidr: '10.20.8.0/24', dns: '10.20.8.3' }, tunnel_inside_cidrs: ['169.254.31.0/30', '169.254.32.0/30'], region: 'eu-north-1', portal_url: PORTAL.url, created_at: '2026-12-04T12:00:05Z' };
  if (SC === 'cleanup') M.cleanup = { deployment_id: 'demo-20261203-090000-112233', phase: 'aws-cleaned', csp_cleanup: 'manual-required', aws_cleaned_at: '2026-12-04T11:02:00Z',
    csp_cleanup_detail: "NIOS-XaaS endpoint 'Infoblox-Sales-demo-20261203-090000-112233-Endpoint' and its universal service/access location are not deleted by this tool", service_network: { cidr: '10.20.4.0/24' } };

  // ------------------------------------------------------------------ fake jobs
  const LINES = {
    deploy: ['+ demo deploy', 'Deployment ID: ' + DEP, 'Mode: NEW', 'Infoblox portal: EU https://csp.eu.infoblox.com', 'Shared VPC: vpc-0a1b2c3d4e5f60718', 'Allocated service network: 10.20.7.0/24 DNS: 10.20.7.3',
      'Tunnel inside CIDRs: 169.254.21.0/30, 169.254.22.0/30', '  > Provisioning/reconciling NIOS-XaaS service and waiting for service IPs', '  ... elapsed=20s', '  OK Provisioning/reconciling NIOS-XaaS service (41s)',
      'Creating customer gateways for PoP 3.120.15.22, 18.196.40.7', 'VPN vpn-0123456789abcdef1 created (169.254.21.0/30)', 'VPN vpn-0fedcba987654321f created (169.254.22.0/30)',
      'Route propagation enabled on rtb-0fedcba9876543210', 'Demo client i-0abc123def4567890 launched', '  > Updating CSP tunnel endpoints with AWS outside IPs',
      '  OK CSP primary and secondary AWS outside tunnel IPs updated.', '  > Waiting for selected IPsec/BGP tunnels to reach UP and learn routes', '  ... Tunnel 1 UP routes=2 · Tunnel 2 UP routes=2',
      'DEMO READY deployment= ' + DEP + ' client= i-0abc123def4567890 dns= 10.20.7.3'],
    plan: ['+ demo deploy --dry-run --new', 'Deployment ID: demo-20261204-120000-9f8e7d', 'Mode: NEW', 'Infoblox portal: EU https://csp.eu.infoblox.com', 'Allocated service network: 10.20.8.0/24 DNS: 10.20.8.3',
      'Tunnel inside CIDRs: 169.254.31.0/30, 169.254.32.0/30', 'PLAN CSP: create NIOS-XaaS at AWS Europe (Frankfurt) DNS=10.20.8.3', 'PLAN route propagation: rtb-0fedcba9876543210',
      'PLAN: NIOS-XaaS + DNS/DHCP/TD + CGWs/VPNs/BGP + dedicated client; no changes made', 'PLAN SAVED: deploy it with "Deploy this plan" in the GUI'],
    cleanup: ['+ demo cleanup --deployment-id ' + DEP, 'Cleaning AWS resources owned by ' + DEP + ' (shared VPC/VGW retained)...', 'Deleting vpn-0123456789abcdef1, vpn-0fedcba987654321f',
      'Waiting for VPN connections to reach state=deleted', 'Deleting cgw-0aa11bb22cc33dd44, cgw-0ee55ff66aa77bb88', 'Terminating i-0abc123def4567890',
      '  ✓ AWS VPNs, customer gateways, demo client and security groups verified removed.', "⚠ NIOS-XaaS endpoint 'Infoblox-Sales-" + DEP + "-Endpoint' is not deleted by this tool.",
      '  Remove it in the Infoblox Portal, then select "Verify & finish cleanup".'],
    finish: ['+ demo cleanup --deployment-id demo-20261203-090000-112233', 'Checking the Infoblox Portal for the deployment endpoint...', '✓ Deployment demo-20261203-090000-112233 fully cleaned (CSP endpoint verified absent). Shared VPC/VGW retained.'],
    dns: ['+ demo telemetry -- dns run --profile normal --query-types A,AAAA --all --limit 10 --duration 30 --rate 1', 'Target NIOS-XaaS DNS 10.20.7.3 (allow-listed)', 'Devices: 10 from Asset Insights · source_mode=spoof',
      'sent=50 answered=50 nxdomain=2', 'sent=150 answered=149 nxdomain=5', 'sent=300 answered=298 nxdomain=9', '✓ DNS run complete: 300 queries, 99.3% answered, 0 errors'],
    td: ['+ demo telemetry -- td run --scenario mixed-workload --all --limit 5 --duration 30', 'Scenario mixed-workload: threat ratio 20% · 100 TIDE domains', 'sent=40 blocked=7 answered=33',
      'sent=110 blocked=21 answered=89', '✓ Threat Defense run complete: 150 queries, 30 to threat domains. Check Security Activity in the Infoblox Portal.'],
    dhcp: ['+ demo telemetry -- dhcp synthetic --count 5 --operation request', 'Relay 10.10.1.123 → DHCP server 10.20.7.3', 'demo-dhcp-0001 02:dd:10:00:00:01 DISCOVER → OFFER 10.40.0.101 → REQUEST → ACK',
      'demo-dhcp-0002 02:dd:10:00:00:02 DISCOVER → OFFER 10.40.0.102 → REQUEST → ACK', 'demo-dhcp-0003 02:dd:10:00:00:03 DISCOVER → OFFER 10.40.0.103 → REQUEST → ACK',
      'demo-dhcp-0004 02:dd:10:00:00:04 DISCOVER → OFFER 10.40.0.104 → REQUEST → ACK', 'demo-dhcp-0005 02:dd:10:00:00:05 DISCOVER → OFFER 10.40.0.105 → REQUEST → ACK', '✓ 5/5 leases acknowledged'],
    generic: ['+ demo telemetry -- …', 'Working…', '✓ completed'],
  };
  function startJob(action, label, kind, lines, step, onDone, rc = 0) {
    if (M.job && M.job.running) { const e = new Error('Another demo operation is already running'); e.status = 409; throw e; }
    M.job = { id: Math.random().toString(16).slice(2, 10), action, label, kind, started: now(), lines, step, onDone, rc, running: true, returncode: null, done: false };
    return jobView();
  }
  function jobView() {
    const j = M.job; if (!j) return null;
    const shown = Math.min(j.lines.length, Math.floor((now() - j.started) / j.step) + 1);
    if (j.running && shown >= j.lines.length && now() - j.started >= j.lines.length * j.step) { j.running = false; j.returncode = j.rc; j.ended = now(); if (j.onDone) j.onDone(); }
    return { id: j.id, action: j.action, label: j.label, kind: j.kind, running: j.running, returncode: j.returncode, started: j.started,
      elapsed: Math.round((j.ended || now()) - j.started), log_tail: j.lines.slice(0, shown) };
  }
  function tickDeploy() {
    const s = M.deploySim; if (!s || !M.job || !M.job.running) return;
    const i = Math.min(5, Math.floor((now() - s.started) / s.per));
    if (i < 5) M.dep = fullDeployment(PHASES[i]);
  }

  // ------------------------------------------------------------------ routes
  function state() {
    tickDeploy(); const job = jobView();
    return { se_identity: 'sanith', customer: 'ACME Bank', shared_identity: false, deployment: M.authed ? M.dep : null, local_record_detected: !!M.dep,
      local_record_phase: M.dep ? M.dep.phase : null, reconciliation: (M.readiness || {}).reconciliation || { state: 'unverified', verified: false, detail: 'Credential/readiness required' },
      job, readiness: M.readiness, credentials: { infoblox_api_key_configured: M.authed }, config_exists: M.configExists,
      data: M.dep && M.dep.phase === 'ready' ? M.data : null, portal: PORTAL, cleanup_enabled: false, pending_plan: M.authed ? M.plan : null, cleanup_pending: M.authed ? M.cleanup : null };
  }
  const configView = () => ({ exists: M.configExists, values: { ...values }, fields, locked: !!M.dep, realms: REALMS, portal: PORTAL, realm_pinned: 'eu',
    locked_reason: M.dep ? `Deployment ${M.dep.deployment_id} is active. Footprint parameters are locked until it is cleaned up.` : '' });

  function run(action, body) {
    if (action === 'deploy') {
      if (body.dry_run) return startJob('deploy', 'Plan new NIOS-XaaS · dry run', 'plan', LINES.plan, 0.35,
        () => { M.plan = { deployment_id: 'demo-20261204-120000-9f8e7d', service_network: { cidr: '10.20.8.0/24', dns: '10.20.8.3' }, tunnel_inside_cidrs: ['169.254.31.0/30', '169.254.32.0/30'], region: 'eu-north-1', portal_url: PORTAL.url, created_at: iso() }; });
      if (M.dep && M.dep.phase === 'ready') return startJob('deploy', 'Resume / reconcile deployment', 'deploy', ['+ demo deploy', 'Mode: RECONCILE/RESUME', '  OK CSP tunnel endpoints and capabilities re-applied.', 'DEMO READY deployment= ' + DEP], 0.8);
      const label = M.plan && !body.new ? 'Deploy saved plan' : 'Deploy new NIOS-XaaS';
      M.plan = null; M.dep = fullDeployment('planned'); M.deploySim = { started: now(), per: 4 };
      return startJob('deploy', label, 'deploy', LINES.deploy, 1.25, () => { M.dep = fullDeployment('ready'); M.data = { assets: 137, tide_domains: 100, tide_fetched_at: iso() }; M.readiness = readiness(); });
    }
    if (action === 'cleanup') {
      // Cleanup is disabled in this release (the backend answers 409); the lines below show the re-enabled flow.
      if (!CLEANUP_ENABLED) { const e = new Error('Cleanup is disabled in this release until the CSP deletion contract and AWS ownership checks are validated.'); e.status = 409; throw e; }
      if (M.cleanup && (!M.dep || body.confirm_deployment_id === M.cleanup.deployment_id)) return startJob('cleanup', 'Cleanup deployment', 'cleanup', LINES.finish, 0.7, () => { M.cleanup = null; });
      if (!M.dep || body.confirm_deployment_id !== M.dep.deployment_id) { const e = new Error('cleanup confirmation must exactly match active deployment ID'); e.status = 400; throw e; }
      return startJob('cleanup', 'Cleanup deployment', 'cleanup', LINES.cleanup, 0.7, () => {
        M.cleanup = { deployment_id: DEP, phase: 'aws-cleaned', csp_cleanup: 'manual-required', aws_cleaned_at: iso(), service_network: M.dep.service_network,
          csp_cleanup_detail: `NIOS-XaaS endpoint 'Infoblox-Sales-${DEP}-Endpoint' and its universal service/access location are not deleted by this tool` };
        M.dep = null; M.data = null; M.readiness = readiness();
      }, 3);
    }
    if (!M.dep || M.dep.phase !== 'ready') { const e = new Error('Services and traffic need a DEMO READY deployment. Finish provisioning first.'); e.status = 409; throw e; }
    const map = {
      dns: ['DNS queries' + (body.dry_run ? ' (dry run)' : ''), 'traffic', LINES.dns], td: [`Threat Defense · ${body.scenario}`, 'traffic', LINES.td],
      dhcp: [`DHCP · ${body.count} synthetic clients (${body.operation})`, 'traffic', LINES.dhcp],
      traffic: ['Full customer demo' + (body.dry_run ? ' (dry run)' : ''), 'traffic', [...LINES.dns.slice(0, 3), ...LINES.dhcp.slice(2, 5), ...LINES.td.slice(1, 4), '✓ Full demo complete. Verification checklist written to reports/']],
      zones: [`DNS zones · ${body.operation}`, 'service', ['+ demo telemetry -- zones ' + body.operation, 'Zone demo.internal. on dns/host for 10.20.7.3', '✓ demo.internal. answers authoritatively (AA flag)']],
      ipam: [`DHCP network (IPAM) · ${body.operation}`, 'service', ['+ demo telemetry -- ipam ' + body.operation, 'IP space demo-' + DEP, 'Subnet 10.40.0.0/24 · range 10.40.0.100–10.40.0.200 → served by 10.20.7.3', '✓ DHCP network ready']],
      tide: ['Fetch TIDE threat domains', 'service', ['+ demo telemetry -- td fetch', 'TIDE active indicators: 100 record(s) -> 100 distinct domain(s)', '✓ snapshot saved: state/tide_domains.json']],
      prepare: ['Prepare Asset Insights inventory + TIDE domains', 'service', ['+ demo telemetry -- prepare', 'Asset Insights: 137 assets (124 with usable IPs)', 'TIDE: 100 threat domains', '✓ data prepared']],
      status: ['Deployment status check', 'status', ['+ demo status', 'Deployment : ' + DEP, '✓ Plan', '✓ NIOS-XaaS', '✓ AWS VPN', '✓ Demo client', '✓ Tunnel endpoints', '✓ BGP / routes', 'Result     : ✓ DEMO READY']],
    };
    const m = map[action] || ['Operation', 'service', LINES.generic];
    return startJob(action === 'traffic' ? 'traffic' : 'telemetry', m[0], m[1], m[2], 0.6);
  }

  function portalInstall(body) {
    const steps = [['docker', 'Docker daemon accessible', 'docker info', 'Docker 25.0.14'], ['runtime', 'Isolated runtime directory ready', 'mkdir -m 700 <users-root>/<workspace>', '/var/lib/infoblox-nios-xaas-demo/users/' + body.workspace],
      ['image', 'Demo image current', 'docker build (only when missing or the source changed)', 'infoblox-nios-xaas-demo:2.2.0 is current'],
      ['container', 'Isolated container started', 'docker run --network host --user <uid:gid> --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE -e INFOBLOX_DEMO_REALM=<realm>', 'Started infoblox-demo-' + body.workspace + ' on 127.0.0.1:18412'],
      ['health', 'Backend API healthy', 'GET /api/health inside the container', 'Healthy · identity ' + body.workspace], ['setup', 'Demo workspace initialized', 'demo setup (creates config.yaml for the selected Infoblox realm)', 'Workspace and config.yaml ready · ' + ((REALMS.find(r => r.realm === body.realm) || {}).label || 'US') + ' portal']];
    M.install = { workspace: body.workspace, customer: body.customer, realm: body.realm, started: now(), steps, done: false };
    return installView();
  }
  function installView() {
    const I = M.install; const t = now() - I.started; const per = 1.3;
    const steps = I.steps.map(([key, label, command, detail], i) => {
      const status = t >= (i + 1) * per ? 'ok' : t >= i * per ? 'running' : 'pending';
      return { key, label, command, status, detail: status === 'ok' ? detail : '', elapsed: status === 'ok' ? per : null };
    });
    const done = steps.every(s => s.status === 'ok');
    if (done && !I.done) { I.done = true; M.workspaces = [{ workspace: I.workspace, customer: I.customer, realm: I.realm, status: 'running', port: 18412 }]; M.configExists = true; }
    return { workspace: I.workspace, customer: I.customer, started: I.started, done, error: null, record: done ? M.workspaces[0] : null,
      log: steps.filter(s => s.status !== 'pending').map(s => '$ ' + s.command), steps };
  }

  async function route(method, path, body) {
    if (path === '/api/health') return M.portal
      ? { ok: true, mode: 'workspace-manager', product: 'Infoblox NIOS-XaaS Demo', realms: REALMS, install_steps: [
          { key: 'docker', label: 'Docker daemon accessible', command: 'docker info' }, { key: 'runtime', label: 'Isolated runtime directory ready', command: 'mkdir -m 700 <users-root>/<workspace>' },
          { key: 'image', label: 'Demo image current', command: 'docker build (only when missing or the source changed)' },
          { key: 'container', label: 'Isolated container started', command: 'docker run --network host --user <uid:gid> --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE -e INFOBLOX_DEMO_REALM=<realm>' },
          { key: 'health', label: 'Backend API healthy', command: 'GET /api/health inside the container' }, { key: 'setup', label: 'Demo workspace initialized', command: 'demo setup (creates config.yaml for the selected Infoblox realm)' }] }
      : { ok: true, mode: 'workspace', product: 'Infoblox NIOS-XaaS Demo', se_identity: 'sanith', customer: 'ACME Bank', workspace: '/workspace', portal: PORTAL, realms: REALMS };
    if (M.portal) {
      if (path === '/api/workspaces') return { workspaces: M.workspaces };
      if (path === '/api/workspaces/install') return portalInstall(body);
      const m = path.match(/^\/api\/workspaces\/([^/]+)(\/.*)$/);
      if (m) { if (m[2] === '/install') return installView(); path = '/api' + m[2]; }
    }
    if (path === '/api/state') return state();
    if (path === '/api/config') {
      if (method === 'POST') { Object.assign(values, body.values || {}); M.configExists = true; }
      return configView();
    }
    if (path === '/api/credentials') { M.authed = true; return { configured: true, persisted: false }; }
    if (path === '/api/readiness') { await new Promise(r => setTimeout(r, 1400)); M.readiness = readiness(); return M.readiness; }
    if (path === '/api/job/stop') { if (M.job && M.job.running) { M.job.running = false; M.job.returncode = 130; M.job.ended = now(); M.job.lines.push('Deployment interrupted. Checkpointed resources were not deleted.'); } return { stopped: true }; }
    const r = path.match(/^\/api\/run\/([a-z]+)$/);
    if (r) { if (r[1] === 'deploy') await new Promise(res => setTimeout(res, 900)); return run(r[1], body || {}); }
    const e = new Error('Not found'); e.status = 404; throw e;
  }

  window.fetch = async function (url, opt = {}) {
    const u = new URL(url, 'http://preview.local');
    const method = (opt.method || 'GET').toUpperCase();
    let body = null; try { body = opt.body ? JSON.parse(opt.body) : null; } catch { body = null; }
    await new Promise(r => setTimeout(r, 120));
    try {
      const data = await route(method, u.pathname, body);
      return new Response(JSON.stringify(data), { status: method === 'POST' && /\/run\//.test(u.pathname) ? 202 : 200, headers: { 'Content-Type': 'application/json' } });
    } catch (e) {
      return new Response(JSON.stringify({ error: e.message }), { status: e.status || 500, headers: { 'Content-Type': 'application/json' } });
    }
  };

  // ------------------------------------------------------------------ scenario switcher
  document.addEventListener('DOMContentLoaded', () => {
    try { localStorage.removeItem('ib.ws'); } catch { /* ignore */ }
    const bar = document.createElement('div');
    bar.className = 'preview-bar';
    const items = [['ready', 'Demo ready'], ['deploying', 'Deploy from scratch'], ['plan', 'Saved plan'], ['cleanup', 'Cleanup pending'], ['portal', 'Portal install']];
    bar.innerHTML = '<b>PREVIEW · sample data</b><span>Pick a scenario. Buttons work against a fake backend.</span>' + items.map(([k, l]) => `<a href="?scenario=${k}" class="${k === SC ? 'on' : ''}">${l}</a>`).join('');
    document.body.appendChild(bar);
  });
})();
