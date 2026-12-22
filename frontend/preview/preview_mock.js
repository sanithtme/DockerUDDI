/* PREVIEW ONLY: an in-browser fake backend so the real Demo Center UI can be opened as a single HTML file.
   Sample data; nothing here talks to AWS or the Infoblox Portal. */
(function () {
  'use strict';
  const qs = new URLSearchParams(location.search);
  // Scenario: ?scenario=… when opened as a local file; remembered in this tab when hosted where query strings are dropped.
  let stored = null; try { stored = sessionStorage.getItem('ib.preview.scenario'); } catch { /* storage unavailable */ }
  const SC = qs.get('scenario') || stored || 'portal';   // start at stage 1 of the SE journey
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
    'services.threat_defense_enabled': true, 'services.security_policy': 'Default Global Policy', 'telemetry_integration.dns_source_mode': 'edns', 'platform.traffic_execution': 'controller_container',
    'telemetry_integration.tide_limit': 100, 'telemetry_integration.max_assets': 500, 'telemetry_integration.dhcp.subnet': '10.10.1.0', 'telemetry_integration.dhcp.cidr': 24,
    'telemetry_integration.dhcp.range_start': '10.10.1.200', 'telemetry_integration.dhcp.range_end': '10.10.1.220',
    'telemetry_integration.dhcp.relay_agent_ip': null,
    // Step 2 extras (SE-editable): sample values so the preview shows more than one zone and range.
    'telemetry_integration.zones.extra': 'corp.internal', 'telemetry_integration.dhcp.extra_ranges': '10.10.1.150-10.10.1.160',
  };
  const REALMS = [{ realm: 'us', label: 'US', url: 'https://csp.infoblox.com' }, { realm: 'eu', label: 'EU', url: 'https://csp.eu.infoblox.com' },
    { realm: 'au', label: 'Sydney', url: 'https://csp.au.infoblox.com' }, { realm: 'stage', label: 'Stage', url: 'https://stage.csp.infoblox.com' }];
  const PORTAL = { realm: 'eu', label: 'EU', url: 'https://csp.eu.infoblox.com', pinned: 'eu', error: null };
  // Mirrors the backend: AWS-side values are administrator-managed (read-only for the SE).
  const CFG_ADMIN = ['platform.aws_region', 'platform.traffic_execution', 'platform.client_instance_type', 'platform.shared_vpc.cidr', 'platform.shared_vpc.client_subnet_cidr',
    'platform.service_network_pool.cidr', 'platform.service_network_pool.prefix', 'vpn.customer_gateway_asn', 'vpn.aws_bgp_asn',
    'telemetry_integration.dhcp.subnet', 'telemetry_integration.dhcp.cidr', 'telemetry_integration.dhcp.range_start', 'telemetry_integration.dhcp.range_end', 'telemetry_integration.dhcp.relay_agent_ip'];
  const fields = Object.fromEntries(Object.keys(values).map(k => [k, { locked: CFG_LOCKED.includes(k), admin: CFG_ADMIN.includes(k) }]));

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
    if (i >= 3) d.traffic_execution = 'controller_container';   // no client EC2: traffic runs from the runtime
    if (i >= 5) d.vpn_telemetry = d.aws_outside_ips.map((ip, n) => ({ vpn: d.vpn_connection_ids[n], outside_ip: ip, status: 'UP', routes: 2, message: '2 BGP ROUTES', observed_at: iso() }));
    return d;
  }
  const checks = () => [
    // Mirrors the backend's readiness: pass / fail / unverified / skipped. Only a fail would block deployment.
    ['Controller workspace', 'deployment', 'pass', 'Isolated workspace for sanith'], ['Controller disk', 'deployment', 'pass', '18.4 GiB free for the workspace (minimum 0.5 GiB)'],
    ['Controller memory', 'deployment', 'pass', '2.9 GiB available (minimum 0.25 GiB)'], ['Infoblox portal', 'deployment', 'pass', 'EU · https://csp.eu.infoblox.com (pinned by installer)'],
    ['Portal DNS resolution', 'deployment', 'pass', 'csp.eu.infoblox.com resolves to 203.0.113.20'], ['Portal HTTPS and TLS', 'deployment', 'pass', 'TLS certificate verified; HTTPS answered (HTTP 200)'],
    ['Infoblox authentication', 'deployment', 'pass', 'Authenticated'], ['NIOS-XaaS API access', 'deployment', 'pass', 'API access confirmed (HTTP 200)'],
    ['Licences and entitlements', 'deployment', 'unverified', 'Not verifiable: no verified licensing API is used. API access is shown separately; a missing NIOS-XaaS entitlement surfaces as an error when the service is created.'],
    ['DNS API access', 'traffic', 'pass', 'API access confirmed (HTTP 200)'], ['DHCP / IPAM API access', 'traffic', 'pass', 'API access confirmed (HTTP 200)'],
    ['Asset Insights API access', 'traffic', 'pass', 'API access confirmed (HTTP 200)'],
    ['TIDE API access', 'traffic', 'unverified', "HTTP 403: access denied (the key's role or tenant entitlement does not allow this API; not proof of a missing licence)"],
    ['Traffic helpers', 'traffic', 'pass', 'Available: dras (DHCP) ok; ibdemo-dnssend (DNS spoof) ok'],
    ['Traffic path from this controller', 'traffic', 'pass', 'controller i-0c0ffee00000c0de1 is in the shared subnet subnet-0def; source/destination check is ON (fine for edns mode; device-IP spoof mode would be dropped)'],
    ['Threat Defense security policy', 'deployment', 'pass', 'policy found'], ['AWS identity', 'deployment', 'pass', 'account 123456789012 in eu-north-1'],
    ['Shared VPC, subnet and route table', 'deployment', 'pass', 'vpc-0abc · subnet-0def · rtb-0123'], ['Shared VGW attached to the VPC', 'deployment', 'pass', 'vgw-0456'],
    ['VPN connections on the shared VGW', 'deployment', 'pass', '6/10 VPN connections on vgw-0456 (AWS default; quota not readable); this deployment needs 2 more'],
    ['Free service networks and tunnel ranges', 'deployment', 'pass', '251 free /24 service network(s), 112 free tunnel pair(s) (shared by every realm; not reserved until deploy)'],
    ['EC2 permissions (dry run)', 'deployment', 'pass', 'CreateCustomerGateway: permitted; CreateSecurityGroup: permitted'],
    ['VPN and customer gateway quotas', 'deployment', 'unverified', 'quotas not readable (AccessDeniedException); grant servicequotas:ListServiceQuotas to check'],
  ].map(([name, scope, state, detail]) => ({ name, scope, state, ok: state === 'pass' ? true : state === 'fail' ? false : null, detail, action: '' }));
  const readiness = () => ({ checked_at: now(), deployment_ready: true, traffic_ready: false, traffic_verified: false, checks: checks(),
    reconciliation: M.dep ? { state: 'verified', verified: true, detail: '2/2 recorded VPN connections found; Owned CSP endpoint found' } : { state: 'none', verified: true, detail: 'No local active deployment record' } });

  // ------------------------------------------------------------------ scenario state
  const SHORT = DEP.split('-').pop();
  // What `demo map` records in state/mapping.json for this deployment.
  const listOf = v => String(v || '').split(/[\s,;]+/).filter(Boolean);
  const mappingSample = () => {
    const zones = [SHORT + '.acmesystems.com', ...listOf(values['telemetry_integration.zones.extra']).map(z => `${SHORT}.${z}`)];
    const ranges = ['10.10.1.200-10.10.1.220', ...listOf(values['telemetry_integration.dhcp.extra_ranges'])];
    const records = zones.flatMap(z => [{ name: 'host1.' + z, type: 'A', value: '10.99.0.10' }, { name: 'host2.' + z, type: 'A', value: '10.99.0.11' }]);
    const n = records.length + zones.length;
    return { checked_at: iso(), ip_space: DEP,
      dns: { status: 'ok', zones, served_by: 'dns/host/2041789', server: '10.20.7.3', created: true, answered: n, expected: n,
        detail: `${n}/${n} names answered authoritatively by 10.20.7.3`, records },
      dhcp: { status: 'ok', ip_space: DEP, server: '10.20.7.3', relay: '10.10.1.123', served_by: 'dhcp/host/4569789', created: true,
        subnets: ['10.10.1.0/24'], ranges, detail: '1/1 subnet(s) present with their range and assigned to dhcp/host/4569789' } };
  };
  const ACCOUNT = { name: 'ACME Bank', id: 'acct-4F2A9C' };   // sample account for the API key (not real)
  const M = { portal: SC === 'portal', ws: null, workspaces: [], install: null, authed: true, readiness: null, dep: null, plan: null, cleanup: null,
    data: null, job: null, deploySim: null, configExists: true };
  if (SC === 'portal') { M.authed = false; M.configExists = false; }
  else M.readiness = readiness();
  if (SC === 'ready' || SC === 'ipam') { M.lastDemo = null; M.mapping = mappingSample(); M.dep = fullDeployment('ready'); M.data = { assets: 137, tide_domains: 100, tide_fetched_at: '2026-12-04T10:41:00Z' }; M.readiness = readiness(); }
  if (SC === 'plan') M.plan = { deployment_id: 'demo-20261204-120000-9f8e7d', service_network: { cidr: '10.20.8.0/24', dns: '10.20.8.3' }, tunnel_inside_cidrs: ['169.254.31.0/30', '169.254.32.0/30'], region: 'eu-north-1', portal_url: PORTAL.url, created_at: '2026-12-04T12:00:05Z' };
  if (SC === 'cleanup') M.cleanup = { deployment_id: 'demo-20261203-090000-112233', phase: 'aws-cleaned', csp_cleanup: 'manual-required', aws_cleaned_at: '2026-12-04T11:02:00Z',
    csp_cleanup_detail: "NIOS-XaaS endpoint 'Infoblox-Sales-demo-20261203-090000-112233-Endpoint' and its universal service/access location are not deleted by this tool", service_network: { cidr: '10.20.4.0/24' } };

  // ------------------------------------------------------------------ sample inventory, TIDE and run results
  const TYPES = ['Windows workstation', 'macOS laptop', 'Linux server', 'Printer', 'IP phone', 'Network switch', 'Wireless AP', 'IoT camera'];
  const SRCS = ['DHCP fingerprint', 'NIOS-X discovery', 'AWS', 'Azure', 'Endpoint agent'];
  const DEVICES = Array.from({ length: 48 }, (_, i) => {
    const t = TYPES[i % TYPES.length], n = i + 1;
    return { asset_id: `ai-${1000 + n}`, hostname: `${['acme-ws', 'acme-mac', 'acme-srv', 'acme-prn', 'acme-phone', 'acme-sw', 'acme-ap', 'acme-cam'][i % 8]}-${String(n).padStart(3, '0')}`,
      ip: i % 11 === 10 ? null : `10.30.${Math.floor(n / 40)}.${(n * 7) % 250 + 2}`, ips: i % 9 === 0 ? 2 : 1,
      mac: `00:1b:${(17 + i).toString(16).padStart(2, '0')}:4c:${(n * 3 % 256).toString(16).padStart(2, '0')}:${(n * 5 % 256).toString(16).padStart(2, '0')}`,
      type: t, vendor: ['Dell', 'Apple', 'HPE', 'HP', 'Cisco', 'Aruba', 'Ubiquiti', 'Axis'][i % 8], os: ['Windows 11', 'macOS 15', 'RHEL 9', null, null, 'IOS-XE', 'ArubaOS', null][i % 8],
      source: SRCS[i % 5] + (i % 3 === 0 ? ',' + SRCS[(i + 2) % 5] : ''), last_seen: '2026-12-04T09:' + String(10 + i % 50).padStart(2, '0') + ':00Z', dns: i % 11 !== 10, dhcp: true };
  });
  const TIDE = [['phish-login-update.example', 'Phishing'], ['c2-beacon-relay.example', 'MalwareC2'], ['dga-xk2q9v7.example', 'MalwareC2DGA'], ['cryptominer-pool.example', 'Cryptocurrency'],
    ['typo-squat-bank.example', 'Phishing'], ['exfil-dns-tunnel.example', 'DataExfiltration'], ['fake-invoice-portal.example', 'Phishing'], ['botnet-gateway.example', 'MalwareC2'],
    ['adware-cdn-push.example', 'Grayware'], ['dga-p3m8w1z.example', 'MalwareC2DGA'], ['ransom-note-host.example', 'Ransomware'], ['credential-harvest.example', 'Phishing']];
  const RUNS = [];
  function addDnsRun(kind, label, mode, total) {
    RUNS.unshift({ kind, label, started: iso(), total, answered: mode === 'spoof' ? total : Math.round(total * 0.97), failed: mode === 'spoof' ? 0 : Math.round(total * 0.03),
      rcodes: mode === 'spoof' ? { NOERROR: total } : { NOERROR: Math.round(total * 0.82), NXDOMAIN: Math.round(total * 0.15) }, source_mode: mode,
      achieved_qps: 9.8, devices: 10, dry_run: false, errors: [] });
  }
  addDnsRun('threat-defense', 'mixed-workload', 'edns', 150); addDnsRun('dns', 'normal', 'edns', 300);
  for (let i = 3; i >= 1; i--) RUNS.unshift({ kind: 'dhcp', run: 'r-sample', outcome: 'dora-complete', lease_check: 'confirmed', asset_id: `dhcp-${SHORT}-000${i}`, operation: 'request', ok: true, dora: { discover: 1, offer: 1, request: 1, ack: 1 }, mac: `02:5a:c3:00:00:0${i}`, ip: `10.10.1.20${i}`, message: 'ok', timestamp: iso() });
  function insights() {
    if (!M.authed) return { locked: true };
    const ready = M.dep && M.dep.phase === 'ready', have = ready && M.data;
    const real = DEVICES, count = (k) => Object.entries(real.reduce((a, d) => { for (const v of String(d[k]).split(',')) a[v] = (a[v] || 0) + 1; return a; }, {})).sort((a, b) => b[1] - a[1]);
    return {
      discovery: have ? { updated_at: '2026-12-04T10:41:00Z', assets: 137, synthetic: 3, distinct_ips: 131, with_ip: 124, with_mac: 137, truncated: false,
        by_source: count('source').map(([k, n]) => [k, n * 3]), by_type: count('type').map(([k, n]) => [k, n * 3]), devices: DEVICES } : null,
      tide: have ? { fetched_at: '2026-12-04T10:41:00Z', count: 100, by_category: [['Phishing', 41], ['MalwareC2', 27], ['MalwareC2DGA', 14], ['Cryptocurrency', 9], ['Ransomware', 5], ['Grayware', 4]], scenario_sets: { blocked: 96, suspicious: 4 },
        sample: TIDE.map(([name, category]) => ({ name, category })) } : null,
      runs: have ? RUNS.slice(0, 40) : [],
      last_demo: have ? M.lastDemo : null,
      traffic: { dns_source_mode: 'spoof', dns_server: '10.20.7.3', telemetry_config: !!ready,
        helpers: { dnssend: true, dras: true, checked: true, ok: true, detail: 'Available: dras (DHCP) ok; ibdemo-dnssend (DNS spoof) ok' },
        dhcp: { server: '10.20.7.3', provider: 'dras', relay: '10.10.1.123', ip_space: ready ? DEP : null, mac_prefix: '02:5a:c3', subnets: ['10.10.1.0/24'], ranges: ['10.10.1.200 – 10.10.1.220'] } },
    };
  }

  // Sample per-module outcome of a `demo traffic` run (mirrors reports/demo-*/summary.json).
  const demoSummary = (dry) => ({ started: iso(), finished: iso(), status: 'ok', result: 'COMPLETED', dry_run: !!dry, assets: 124,
    discovery: { discovery: 'ok', discovered: 137, eligible: 124 },
    steps: [['Deployment readiness', 'ok', '2 checks, 0 failed'], ['Asset discovery', 'ok', '137 raw -> 137 assets (0 duplicates merged, 0 bad IP, 0 bad MAC); 124 with a usable private IP (used for DNS and Threat Defense); 137 with a MAC (not used: DHCP traffic uses synthetic clients)'],
      ['Threat intelligence (TIDE)', 'ok', 'using the existing TIDE snapshot'], ['Asset correlation', 'ok', '124 eligible asset(s) in scope, correlated by asset ID, IP and MAC'],
      ['Test zones: create and verify the server is authoritative', 'ok', '0 zone(s) created, 1 present'], ['DHCP network: create subnet/range and assign the server', 'ok', 'subnet present'],
      ['Normal DNS activity', 'ok', dry ? 'dry run: 0 queries sent' : '1240 queries, 1240 answered, 0 failed'], ['Internal-domain queries (server acts as authoritative)', 'ok', '10 queries from 5 device(s); 10 answered authoritatively'],
      ['Threat Defense scenarios', 'ok', 'ran 3 scenario(s)'], ['Synthetic DHCP traffic', 'ok', 'dras: clients 5: DISCOVER 5, OFFER 5, REQUEST 5, ACK 5, NAK 0; leases 5, failed 0; in portal: confirmed 5, not visible yet 0, check unavailable 0; renew 5/5'],
      ['Portal verification checklist', 'ok', 'checklist written to reports/']].map(([n, st, d], i) => ({ name: `${i + 1}. ${n}`, status: st, detail: d })) });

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
    dhcp: ['+ demo telemetry -- dhcp synthetic --count 5 --operation request',
      "DHCP network: IP space '" + DEP + "' present; subnets created 0, present 1; ranges created 0, present 1; served by dhcp/host/4569789",
      'Checking that the leases appear in the portal (up to 180s)…', '   4/5 lease(s) visible in the portal; checking again in 20s',
      'CLIENT              OUTCOME        MAC                LEASE        IN PORTAL  MESSAGE',
      'dhcp-' + SHORT + '-0001  dora-complete  02:5a:c3:00:00:01  10.10.1.201  confirmed  ACK 10.10.1.201',
      'dhcp-' + SHORT + '-0002  dora-complete  02:5a:c3:00:00:02  10.10.1.202  confirmed  ACK 10.10.1.202',
      'dhcp-' + SHORT + '-0003  dora-complete  02:5a:c3:00:00:03  10.10.1.203  confirmed  ACK 10.10.1.203',
      'dhcp-' + SHORT + '-0004  dora-complete  02:5a:c3:00:00:04  10.10.1.204  confirmed  ACK 10.10.1.204',
      'dhcp-' + SHORT + '-0005  dora-complete  02:5a:c3:00:00:05  10.10.1.205  confirmed  ACK 10.10.1.205',
      'clients 5: DISCOVER 5, OFFER 5, REQUEST 5, ACK 5, NAK 0; leases 5, failed 0; in portal: confirmed 5, not visible yet 0, check unavailable 0',
      'Provider: dras (capability-scoped DHCP relay simulator).'],
    generic: ['+ demo telemetry -- …', 'Working…', '✓ completed'],
  };
  // The full demo prints what orchestrator/runner.py prints: '== N. stage', progress lines, then '   <mark> detail'.
  const MARK = { ok: '\u2713', warn: '\u26a0', failed: '\u2717', skipped: 'SKIPPED' };
  function runnerLines(sum) {
    const out = ['+ demo traffic', 'Infrastructure: xaas  DNS target: 10.20.7.3:53  dry-run: ' + (sum.dry_run ? 'True' : 'False')];
    sum.steps.forEach(st => { out.push('', '== ' + st.name, '   working…'); out.push(`   ${MARK[st.status]} ${st.detail}`); });
    return [...out, '', 'Result: ' + sum.result];
  }
  // Same parsing as demo_web.app.traffic_stages.
  function stagesOf(lines, running) {
    const out = [];
    for (const l of lines) {
      const h = l.match(/^== (\d+)\. (.+)$/); if (h) { out.push({ n: +h[1], name: h[2], status: 'run', detail: '' }); continue; }
      const d = l.match(/^   (\u2713|\u26a0|\u2717|SKIPPED) ?(.*)$/);
      if (d && out.length) { out[out.length - 1].status = { '\u2713': 'ok', '\u26a0': 'warn', '\u2717': 'failed', SKIPPED: 'skipped' }[d[1]]; out[out.length - 1].detail = d[2]; }
    }
    if (!running) out.forEach(st => { if (st.status === 'run') st.status = 'interrupted'; });
    return out;
  }
  function startJob(action, label, kind, lines, step, onDone, rc = 0) {
    if (M.job && M.job.running) { const e = new Error('Another demo operation is already running'); e.status = 409; throw e; }
    M.job = { id: Math.random().toString(16).slice(2, 10), action, label, kind, started: now(), lines, step, onDone, rc, running: true, returncode: null, done: false };
    return jobView();
  }
  function jobView() {
    const j = M.job; if (!j) return null;
    const shown = Math.min(j.lines.length, Math.floor((now() - j.started) / j.step) + 1);
    if (j.running && shown >= j.lines.length && now() - j.started >= j.lines.length * j.step) { j.running = false; j.returncode = j.rc; j.ended = now(); if (j.onDone) j.onDone(); }
    const v = { id: j.id, action: j.action, label: j.label, kind: j.kind, running: j.running, returncode: j.returncode, started: j.started,
      elapsed: Math.round((j.ended || now()) - j.started), log_tail: j.lines.slice(0, shown) };
    if (j.action === 'traffic') v.stages = stagesOf(v.log_tail, j.running);
    return v;
  }
  function tickDeploy() {
    const s = M.deploySim; if (!s || !M.job || !M.job.running) return;
    const i = Math.min(5, Math.floor((now() - s.started) / s.per));
    if (i < 5) M.dep = fullDeployment(PHASES[i]);
  }

  // ------------------------------------------------------------------ routes
  function state() {
    tickDeploy(); const job = jobView();
    const sch = M.schedule ? { ...M.schedule, next_in: Math.max(0, Math.round(M.schedule.next_at - now())) } : null;
    if (sch && sch.next_in === 0 && M.schedule.runs < 99) { M.schedule.runs += 1; M.schedule.next_at = now() + M.schedule.every_minutes * 60; }
    return { schedule: sch, account: { name: 'ACME Bank', id: 'acct-4F2A9C' }, se_identity: 'sanith', customer: 'ACME Bank', shared_identity: false, deployment: M.authed ? M.dep : null, local_record_detected: !!M.dep,
      local_record_phase: M.dep ? M.dep.phase : null, reconciliation: (M.readiness || {}).reconciliation || { state: 'unverified', verified: false, detail: 'Credential/readiness required' },
      job, readiness: M.readiness, credentials: { infoblox_api_key_configured: M.authed }, config_exists: M.configExists,
      data: M.dep && M.dep.phase === 'ready' ? M.data : null, portal: PORTAL,
      // Mirrors the backend's status confirmation: a verified live check of a ready deployment.
      ready_verified: !!(M.authed && M.dep && M.dep.phase === 'ready'), status_source: M.readiness ? 'live' : 'checkpoint',
      verified_at: M.readiness ? Date.now() / 1000 - 120 : null, live: null,
      expiry: M.dep ? { status: 'active', expires_at: new Date(Date.now() + (M.extended ? 49.5 : 29.5) * 86400000).toISOString().replace(/\.\d+Z$/, 'Z'), hours_left: (M.extended ? 49.5 : 29.5) * 24, host_report: { status: 'active', generated_at: new Date().toISOString() }, extendable: !M.extended, extension_days: 20, extended_at: M.extended || null } : null, mapping: M.dep && M.dep.phase === 'ready' ? M.mapping : null, cleanup_enabled: false, pending_plan: M.authed ? M.plan : null, cleanup_pending: M.authed ? M.cleanup : null };
  }
  const configView = () => ({ exists: M.configExists, values: { ...values }, fields, locked: !!M.dep, realms: REALMS, portal: PORTAL, realm_pinned: 'eu', locations: [], location_validated: false, admin_edit: !!M.admin,
    dhcp_scope: { subnet: '10.10.1.0', cidr: 24, range_start: '10.10.1.200', range_end: '10.10.1.220', relay: '10.10.1.123', derived: true },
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
      traffic: ['Full customer demo' + (body.dry_run ? ' (dry run)' : ''), 'traffic', runnerLines(demoSummary(body.dry_run))],
      zones: [`DNS zones · ${body.operation}`, 'service', ['+ demo telemetry -- zones ' + body.operation, 'Zone demo.internal. on dns/host for 10.20.7.3', '✓ demo.internal. answers authoritatively (AA flag)']],
      ipam: [`DHCP network (IPAM) · ${body.operation}`, 'service', ['+ demo telemetry -- ipam ' + body.operation, 'IP space ' + DEP, 'Subnet 10.10.1.0/24 · range 10.10.1.200–10.10.1.220 → served by 10.20.7.3', '✓ DHCP network ready']],
      tide: ['Fetch TIDE threat domains', 'service', ['+ demo telemetry -- td fetch', 'TIDE active indicators: 100 record(s) -> 100 distinct domain(s)', '✓ snapshot saved: state/tide_domains.json']],
      discover: ['Discover devices (Asset Insights)', 'service', ['+ demo telemetry -- discover', 'Asset Insights: 137 assets (124 with usable IPs), 3 new, 134 updated', '✓ inventory saved: state/assets.json']],
      dnsquery: [`Test query · ${body.qtype} ${body.name}`, 'traffic', ['+ demo telemetry -- dns query --asset ' + body.asset_id + ' --name ' + body.name + ' --type ' + body.qtype, 'source_mode=spoof via ibdemo-dnssend: 1 query sent as ' + body.asset_id, '✓ sent (send-only; see the portal for the answer)']],
      map: ['Map DNS zone and DHCP scope to this NIOS-XaaS', 'service', ['+ demo telemetry -- map', 'DNS zone ' + SHORT + '.acmesystems.com: created, 2 record(s), served by dns/host/2041789',
        'Checking that 10.20.7.3 answers authoritatively (up to 90s)…', '   ✓ 3/3 names answered authoritatively by 10.20.7.3',
        "DHCP scope 10.10.1.0/24 range 10.10.1.200-10.10.1.220 in IP space '" + DEP + "': 1/1 subnet(s) present with their range and assigned to dhcp/host/4569789", 'Mapping complete.']],
      prepare: ['Prepare Asset Insights inventory + TIDE domains', 'service', ['+ demo telemetry -- prepare', 'Asset Insights: 137 assets (124 with usable IPs)', 'TIDE: 100 threat domains', '✓ data prepared']],
      status: ['Deployment status check', 'status', ['+ demo status', 'Deployment : ' + DEP, '✓ Plan', '✓ NIOS-XaaS', '✓ AWS VPN', '✓ Demo client', '✓ Tunnel endpoints', '✓ BGP / routes', 'Result     : ✓ DEMO READY']],
    };
    if (action === 'ipam' && body.operation === 'leases') map.ipam = ['DHCP leases · read back from the portal', 'service', ['+ demo telemetry -- ipam leases', 'IP space ' + DEP + ': 6 lease(s)', '02:5a:c3:00:00:01  10.10.1.201  dhcp-' + SHORT + '-0001  active', '02:5a:c3:00:00:02  10.10.1.202  dhcp-' + SHORT + '-0002  active', '✓ 6 leases read']];
    const m = map[action] || ['Operation', 'service', LINES.generic];
    const after = action === 'traffic' ? () => { M.lastDemo = demoSummary(body.dry_run); }
      : action === 'map' ? () => { M.mapping = mappingSample(); }
      : action === 'dns' && !body.dry_run ? () => addDnsRun('dns', body.profile || 'normal', body.source_mode || 'spoof', Math.round((body.limit || 10) * (body.rate || 1) * (body.duration || 30)))
      : action === 'td' && !body.dry_run ? () => addDnsRun('threat-defense', body.scenario, body.source_mode || 'spoof', Math.round((body.limit || 5) * (body.rate || 1) * (body.duration || 30)))
      : action === 'dhcp' && !body.dry_run ? () => { const run = 'r-' + Date.now(); for (let i = 1; i <= (body.count || 5); i++) RUNS.unshift({ kind: 'dhcp', run, outcome: body.operation === 'discover' ? 'offer' : 'dora-complete', lease_check: body.operation === 'discover' ? '' : 'confirmed', asset_id: `dhcp-${SHORT}-${String(i).padStart(4, '0')}`, operation: body.operation, ok: true, dora: body.operation === 'discover' ? { discover: 1, offer: 1 } : { discover: 1, offer: 1, request: 1, ack: 1 }, mac: `02:5a:c3:00:00:${i.toString(16).padStart(2, '0')}`, ip: body.operation === 'discover' ? `offer 10.10.1.${205 + i}` : `10.10.1.${205 + i}`, message: 'ok', timestamp: iso() }); } : null;
    return startJob(action === 'traffic' ? 'traffic' : 'telemetry', m[0], m[1], m[2], 0.6, after);
  }

  function portalInstall(body) {
    const steps = [['docker', 'Docker daemon accessible', 'docker info', 'Docker 25.0.14'], ['runtime', 'Isolated runtime directory ready', 'mkdir -m 700 <users-root>/<workspace>', '/var/lib/infoblox-nios-xaas-demo/users/' + body.workspace],
      ['image', 'Demo image current', 'docker build (only when missing or the source changed)', 'infoblox-nios-xaas-demo-backend-mvp:1.3.0 is current'],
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
    if (done && !I.done) {
      I.done = true; M.configExists = true;
      // Inventory: this POC account plus a second, older one this browser also holds a code for.
      M.workspaces = [{ workspace: I.workspace, customer: I.customer, realm: I.realm, status: 'running', port: 18412, account: ACCOUNT, account_label: ACCOUNT.name, deployments: [] },
        { workspace: 'globex-7d01e2', realm: 'us', status: 'running', port: 18413, account: { name: 'Globex Corp', id: 'acct-7D01E2' }, account_label: 'Globex Corp',
          deployments: [{ deployment_id: 'demo-20261208-101500-91ab3c', phase: 'ready', service_location: 'AWS US East (N. Virginia)', expiry: 'due-soon', expires_at: new Date(Date.now() + 20 * 3600e3).toISOString().replace(/\.\d+Z$/, 'Z'), hours_left: 20 }] }];
    }
    return { workspace: I.workspace, customer: I.customer, started: I.started, done, error: null, record: done ? M.workspaces[0] : null,
      log: steps.filter(s => s.status !== 'pending').map(s => '$ ' + s.command), steps };
  }

  // ------------------------------------------------------------------ Universal IPAM story (feature flag uipam)
  // Evidence comes from window.UIPAM_SAMPLES, produced offline by the real kit (scripts/build_uipam_preview_data.py).
  const FEATURES = { uipam: true };
  const UI = window.UIPAM_SAMPLES || null;
  const clone = o => JSON.parse(JSON.stringify(o));
  if (SC === 'ipam' && !location.hash) { try { history.replaceState(null, '', '#ipam'); } catch { /* sandboxed */ } }
  const IP = { evidence: null, planned_at: null, sample: '' };
  { const k = qs.get('ipam'); if (UI && UI[k] && UI[k].steps) { IP.sample = k; IP.evidence = clone(UI[k]); IP.planned_at = iso(); } }   // ?ipam=live|rehearsal|verified opens a sample directly
  function ipamView() {
    if (!UI) { const e = new Error('IPAM sample data missing from this preview build'); e.status = 500; throw e; }
    return { prefix: UI.verified.prefix, fixtures: UI.verified.fixtures, shots: window.IPAM_SHOTS || {}, ui_ids: UI.ui_ids, ui_texts: Object.fromEntries(UI.verified.ui_checks.map(c => [c.id, c.text])), recipes: UI.recipes, evidence: IP.evidence, planned_at: IP.planned_at,
      sample: IP.sample, samples: ['live', 'rehearsal', 'verified'].map(k => ({ key: k, label: UI[k].label, note: UI[k].note })) };
  }
  function ipamBuilt() {   // a fresh lab build: the verified sample, nothing attested yet, one realm association not yet visible
    const ev = clone(UI.verified);
    ev.run.run_id = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-') + '-' + Math.floor(1000 + Math.random() * 9000);
    ev.run.created_at = iso(); ev.run.tenant_host = PORTAL.url.replace('https://', ''); ev.attest = { ui_verified: [], leases_confirmed: false };
    ev.label = 'This preview build'; ev.note = 'Built in this preview session.';
    const a = ev.steps.find(t => t.sid === 'u7.assoc_acq');
    if (a) { a.status = 'request accepted'; a.readback = 'association accepted; the realm is not visible on read-back yet (the Portal applies it asynchronously)'; }
    return ev;
  }
  function uipam(method, path, body) {
    if (method === 'GET') return ipamView();
    const fx = UI.verified.fixtures, pre = UI.verified.prefix;
    if (path === '/api/uipam/sample') { IP.sample = body.key || ''; IP.evidence = body.key ? clone(UI[body.key]) : null; IP.planned_at = body.key ? iso() : null; return ipamView(); }
    if (path === '/api/uipam/attest') { if (IP.evidence) IP.evidence.attest = { ui_verified: body.ui_verified || [], leases_confirmed: !!body.leases_confirmed }; return ipamView(); }
    if (path === '/api/uipam/cleanup') {
      if (!IP.evidence || body.run_id !== IP.evidence.run.run_id) { const e = new Error('Run id does not match this deployment\'s last IPAM run'); e.status = 409; throw e; }
      const n = IP.evidence.created;
      startJob('uipam', 'IPAM story · clean up lab fixtures', 'uipam', ['+ uipam_federation_demo cleanup --run ' + body.run_id + ' --yes', `Deleting ${n} object(s) created by this run, newest first`,
        `✓ ${n} deleted and confirmed absent`, 'Objects not created by this run were left alone.'], 0.6, () => { IP.evidence = null; IP.planned_at = null; IP.sample = ''; });
      return ipamView();
    }
    if (body.mode === 'plan') {
      startJob('uipam', 'IPAM story · plan (dry run)', 'uipam', ['+ uipam_federation_demo run --chapters P,1-8,F' + (body.next_available ? ' --next-available' : '') + ' --prefix-tag a1b2c3   (dry run: no writes)',
        `Realms: ${fx.corp}, ${fx.acq}, ${fx.assess}`, `IP spaces: ${fx.west}, ${fx.east}, ${fx.plant}, ${fx.lab}, ${fx.copycorp}, ${fx.copyacq}`,
        'Blocks: 10.10.0.0/16, 10.210.0.0/16 (federated), 10.250.0.0/16 (reserved), 192.168.0.0/16 (overlapping)', `Would create 33 object(s), every name starting ${pre}`, '✓ Plan saved. Nothing was written to the tenant.'], 0.5,
        () => { IP.planned_at = iso(); });
      return ipamView();
    }
    if (body.mode === 'seed') {
      if (!IP.planned_at) { const e = new Error('Run Plan (dry run) first'); e.status = 409; throw e; }
      startJob('uipam', 'IPAM story · build lab fixtures', 'uipam', ['+ uipam_federation_demo run --yes --chapters P,1-8,F' + (body.next_available ? ' --next-available' : '') + ' --prefix-tag a1b2c3',
        '== P  projected report (read-only): 1 repeated prefix across 2 IP spaces', '== 1  find the network: 2 subnets created, read back', '== 2  one view, conflicts: duplicate in DEMO realm refused (delegation), lab copy accepted',
        '== 3  ownership: overlapping stores accepted; late overlap refused', '== 4  reserved 10.250.0.0/16: create inside refused (reserved)', '== 5  next available: 1 candidate /24 returned and created',
        '== 6-7  acquisition: Acq realm, replacement owner; 1 association still pending on read-back', '== 8  DHCP objects in a lab space (no traffic sent)', '✓ 33 object(s) created; 35 of 36 steps read back'], 0.7,
        () => { IP.evidence = ipamBuilt(); IP.sample = ''; });
      return ipamView();
    }
    if (body.mode === 'verify') {
      startJob('uipam', 'IPAM story · verify (read-only)', 'uipam', ['+ uipam_federation_demo verify --run ' + (IP.evidence ? IP.evidence.run.run_id : ''), 'GET only: reading back every object this run recorded',
        '✓ u7.assoc_acq: the space and its subnet records now show the realm', '✓ Every step read back. Nothing was written.'], 0.6,
        () => { const a = IP.evidence && IP.evidence.steps.find(t => t.sid === 'u7.assoc_acq'); if (a && a.status === 'request accepted') { a.status = 'read-back confirmed'; a.readback = 'the space and its subnet records show the realm'; } });
      return ipamView();
    }
    const e = new Error('Unknown IPAM action'); e.status = 400; throw e;
  }

  async function route(method, path, body, headers) {
    // Administrator view: the real portal checks the controller's administrator code; the preview accepts any code.
    M.admin = M.portal && !!(headers || {})['X-Infoblox-Demo-Admin-Code'];
    if (path === '/api/health') return M.portal
      ? { ok: true, mode: 'workspace-manager', product: 'Infoblox NIOS-XaaS Demo', realms: REALMS, features: FEATURES, admin: M.admin, admin_login: 'code', install_steps: [
          { key: 'docker', label: 'Docker daemon accessible', command: 'docker info' }, { key: 'runtime', label: 'Isolated runtime directory ready', command: 'mkdir -m 700 <users-root>/<workspace>' },
          { key: 'image', label: 'Demo image current', command: 'docker build (only when missing or the source changed)' },
          { key: 'container', label: 'Isolated container started', command: 'docker run --network host --user <uid:gid> --cap-drop ALL --cap-add NET_RAW --cap-add NET_BIND_SERVICE -e INFOBLOX_DEMO_REALM=<realm>' },
          { key: 'health', label: 'Backend API healthy', command: 'GET /api/health inside the container' }, { key: 'setup', label: 'Demo workspace initialized', command: 'demo setup (creates config.yaml for the selected Infoblox realm)' }] }
      : { ok: true, mode: 'workspace', product: 'Infoblox NIOS-XaaS Demo', features: FEATURES, se_identity: 'sanith', customer: 'ACME Bank', workspace: '/workspace', portal: PORTAL, realms: REALMS };
    if (M.portal) {
      if (path === '/api/workspaces') return { workspaces: M.workspaces };
      if (path === '/api/workspaces/install') return { ...portalInstall(body), access_code: 'preview-sample-code-not-real' };
      if (path === '/api/workspaces/connect') {   // step 1: API key + realm; the sample account names the workspace
        if (!body.realm) throw Object.assign(new Error('Select the Infoblox realm'), { status: 400 });
        const ws = body.workspace || 'acme-bank-4f2a9c';
        portalInstall({ workspace: ws, customer: ACCOUNT.name, realm: body.realm });
        M.install.steps.push(['apikey', 'API key handed to the workspace', 'POST /api/credentials (kept in memory, never written to disk)', 'Accepted · account ' + ACCOUNT.name]);
        M.authed = true;
        return { ...installView(), account: ACCOUNT, access_code: 'preview-sample-code-not-real' };
      }
      const m = path.match(/^\/api\/workspaces\/([^/]+)(\/.*)$/);
      if (m) { if (m[2] === '/install') return installView(); path = '/api' + m[2]; }
    }
    if (path === '/api/state') return state();
    if (path.startsWith('/api/uipam')) return uipam(method, path, body || {});
    if (path === '/api/insights') return insights();
    if (path === '/api/config') {
      if (method === 'POST') {
        const before = [values['telemetry_integration.zones.extra'], values['telemetry_integration.dhcp.extra_ranges']].join('|');
        Object.assign(values, body.values || {}); M.configExists = true;
        const changed = before !== [values['telemetry_integration.zones.extra'], values['telemetry_integration.dhcp.extra_ranges']].join('|');
        if (changed && M.dep && M.dep.phase === 'ready') { M.mapping = mappingSample(); return { ...configView(), applied: { state: 'mapping', detail: 'Saved. Creating the new zones and ranges now (step 4 shows the result).' } }; }
      }
      return configView();
    }
    if (path === '/api/credentials') { M.authed = true; return { configured: true, persisted: false, account: ACCOUNT }; }
    if (path === '/api/schedule') {   // repeating traffic: the real container runs it on a timer; the preview only counts
      const labels = { traffic: 'Full demo', dns: 'DNS queries', td: 'Threat Defense', dhcp: 'DHCP' };
      M.schedule = { action: body.action, label: labels[body.action], body: body.body, every_minutes: body.every_minutes, hours: body.hours, created_at: now(), until: now() + body.hours * 3600, next_at: now() + 45, runs: 0, last: null, waiting: null };
      return { schedule: M.schedule };
    }
    if (path === '/api/schedule/stop') { M.schedule = null; return { schedule: null }; }
    if (path === '/api/expiry/extend') { M.extended = new Date().toISOString().replace(/\.\d+Z$/, 'Z'); return { expiry: state().expiry }; }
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
      const data = await route(method, u.pathname, body, opt.headers);
      return new Response(JSON.stringify(data), { status: method === 'POST' && /\/run\//.test(u.pathname) ? 202 : 200, headers: { 'Content-Type': 'application/json' } });
    } catch (e) {
      return new Response(JSON.stringify({ error: e.message }), { status: e.status || 500, headers: { 'Content-Type': 'application/json' } });
    }
  };

  // ------------------------------------------------------------------ scenario switcher (the SE journey, in order)
  // Journey stages are practice starting points: finished ones are ticked but stay clickable, and the bar moves on by
  // itself when an install or a deployment finishes (like the step rail, which also keeps finished steps clickable).
  const JOURNEY = [['portal', 'Portal install'], ['deploying', 'Deploy from scratch'], ['ready', 'Demo ready']];
  const SIDE = [['plan', 'Saved plan'], ['cleanup', 'Cleanup pending'], ['ipam', 'IPAM story']];
  const stageNow = () => {
    if (SC === 'plan' || SC === 'cleanup' || SC === 'ipam') return SC;
    if (M.dep && M.dep.phase === 'ready') return 'ready';
    if (SC === 'portal' && !(M.install && M.install.done)) return 'portal';
    return 'deploying';
  };
  document.addEventListener('DOMContentLoaded', () => {
    try { localStorage.removeItem('ib.ws'); } catch { /* ignore */ }
    const bar = document.createElement('div');
    bar.className = 'preview-bar';
    let cur = stageNow();
    const draw = () => {
      const pos = JOURNEY.findIndex(([k]) => k === cur);
      const doneUpTo = pos >= 0 ? pos : 1;                    // a side case implies the workspace already exists
      bar.innerHTML = '<b>PREVIEW · sample data</b><span>Follow the SE journey in order. Finished stages are ticked and stay clickable.</span>'
        + JOURNEY.map(([k, l], i) => `<a href="?scenario=${k}" data-sc="${k}" class="${k === cur ? 'on' : i < doneUpTo ? 'done' : ''}"><em>${i + 1}</em>${l}</a>`).join('')
        + '<i>Side cases</i>'
        + SIDE.map(([k, l]) => `<a href="?scenario=${k}" data-sc="${k}" class="${k === cur ? 'on' : ''}"><em>·</em>${l}</a>`).join('')
        + (SC === 'ipam' ? '<i>IPAM evidence (preview only)</i>' + [['', 'Not built yet'], ['live', 'Imported live report'], ['rehearsal', 'Rehearsal on the mock'], ['verified', 'Built and verified (sample)']]
          .map(([k, l]) => `<a href="#" data-ipam-sample="${k}" class="${(IP.sample || '') === k ? 'on' : ''}"><em>·</em>${l}</a>`).join('') : '');
    };
    draw();
    bar.addEventListener('click', e => {
      const smp = e.target.closest('[data-ipam-sample]');
      if (smp) { e.preventDefault(); wsApi('/uipam/sample', { method: 'POST', body: { key: smp.dataset.ipamSample } }).then(async () => { await loadIpam(); render(); draw(); }); return; }
      const el = e.target.closest('[data-sc]'); if (!el) return;
      try { sessionStorage.setItem('ib.preview.scenario', el.dataset.sc); e.preventDefault(); location.hash = ''; location.reload(); } catch { /* fall back to the ?scenario= link */ }
    });
    const shell = document.querySelector('.shell');           // before the page, so it can stick to the top on narrow screens
    if (shell) shell.parentNode.insertBefore(bar, shell); else document.body.appendChild(bar);
    const NEXT = { deploying: 'Workspace installed: you are now at step 2, Deploy from scratch.', ready: 'Deployment finished: you are now at step 3, Demo ready.' };
    setInterval(() => {
      const now = stageNow();
      if (now === cur) return;
      cur = now; draw();
      try { sessionStorage.setItem('ib.preview.scenario', now); } catch { /* storage unavailable */ }
      if (NEXT[now] && typeof toast === 'function') toast(NEXT[now]);
    }, 1000);
  });
})();
