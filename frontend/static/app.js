/* Infoblox NIOS-XaaS Demo Center
 * One UI for both servers:
 *   - host portal (workspace_web, mode "workspace-manager"): step 1 runs the installer, then every call is
 *     proxied to the selected workspace container under /api/workspaces/<name>/...
 *   - in-container web UI (demo_web, mode "workspace"): the workspace already exists; calls go to /api/...
 * The backend stays authoritative for every gate; the browser only explains and asks.
 */
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = x => String(x ?? '—').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* storage unavailable */ } },
};
const fmtDur = s => { s = Math.max(0, Math.round(s || 0)); const m = Math.floor(s / 60); return m ? `${m}m ${String(s % 60).padStart(2, '0')}s` : `${s}s`; };
const num = n => Number(n).toLocaleString(undefined, { maximumFractionDigits: 1 });

/* ------------------------------------------------------------------ icons */
const ICONS = {
  box: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
  folder: '<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  shield: '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M10.8 12.2 20 3M17 6l3 3M14 9l2 2"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  server: '<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>',
  wave: '<path d="M3 12h3l3-8 6 16 3-8h3"/>',
  sync: '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16M3 12a9 9 0 0 1 15.5-6.2L21 8"/><path d="M21 3v5h-5M3 21v-5h5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"/>',
  plug: '<path d="M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4"/>',
  play: '<path d="M7 4v16l13-8z"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14a6 6 0 0 1 3.5 6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  gauge: '<path d="M4 18a9 9 0 1 1 16 0"/><path d="m12 14 4-5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  term: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/>',
  cloud: '<path d="M7 18a5 5 0 1 1 1-9.9A6 6 0 0 1 19.5 10 4 4 0 0 1 18 18z"/>',
  laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
  router: '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 16.5h.01M11 16.5h.01M8 13l4-7 4 7"/>',
  check: '<path d="m5 12 5 5 9-10"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  alert: '<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17h.01"/>',
  db: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
  bug: '<rect x="7" y="7" width="10" height="13" rx="5"/><path d="M12 7V4M7 12H3M21 12h-4M7 17l-3 2M17 17l3 2M7 8 4 6M17 8l3-2"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  building: '<path d="M4 21V5l8-2v18M12 9h8v12M8 8h.01M8 12h.01M8 16h.01M16 13h.01M16 17h.01"/>',
  rocket: '<path d="M5 15c-1.5 1.5-2 5-2 5s3.5-.5 5-2M9 18l-3-3M14.5 4.5C17 2 21 3 21 3s1 4-1.5 6.5L13 16l-5-5z"/><circle cx="15.5" cy="8.5" r="1.5"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
};
const ico = (n, s = 18) => `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n] || ''}</svg>`;
const hydrateIcons = (root = document) => $$('[data-ico]', root).forEach(el => { if (!el.firstChild) el.innerHTML = ico(el.dataset.ico, el.classList.contains('b-ico') ? 16 : 18); });

/* ------------------------------------------------------------------ static data */
const ALL_STEPS = [
  { id: 'install', title: 'Connect account', sub: 'API key and realm' },
  { id: 'access', title: 'Access & services', sub: 'Checked automatically · DNS · DHCP · TD' },
  { id: 'provision', title: 'Provision NIOS-XaaS', sub: 'Live progress' },
  { id: 'status', title: 'Deployment status', sub: 'Connection · DNS zone · DHCP scope' },
  { id: 'traffic', title: 'Generate traffic', sub: 'DNS · TD · DHCP queries' },
  { id: 'ipam', title: 'Universal IPAM story', sub: 'Ownership · conflicts · allocation', feature: 'uipam' },
];
// Steps behind a feature flag appear only when /api/health lists the feature (boot() rebuilds the rail).
let STEPS = ALL_STEPS.filter(s => !s.feature);
const stepsFor = h => ALL_STEPS.filter(s => !s.feature || h?.features?.[s.feature]);
/* How DNS / Threat Defense queries carry a device's identity (backend --source-mode). */
const MODES = [
  { v: 'spoof', label: 'Device IP', help: 'Each query leaves with the device\'s own IP as its source, so the portal attributes it to that asset. Sent through the ibdemo-dnssend helper; send-only, so answers are seen in the portal, not here. AWS drops these packets while the controller\'s source/destination check is on (see the Traffic path check in step 2).' },
  { v: 'edns', label: 'EDNS tag', help: 'Queries come from this controller and carry the device IP (and MAC) in an EDNS option. The portal attributes them only if a NIOS/NIOS-X forwarder passes the option on; confirm with a capture.' },
  { v: 'direct', label: 'Controller', help: 'Queries come from this controller\'s IP. Activity is real but attributed to the controller, not the devices; answers are recorded.' },
  { v: 'bind', label: 'Bind', help: 'Binds to each device IP before sending. Works only for addresses this host actually owns (lab aliases); otherwise falls back to the controller.' },
];
const modeLabel = v => MODES.find(m => m.v === v)?.label || v || '—';
/* Infoblox Portal realms. The backend's /api/health "realms" list is authoritative; this is the offline fallback. */
const REALMS_FALLBACK = [
  { realm: 'us', label: 'US', url: 'https://csp.infoblox.com' },
  { realm: 'eu', label: 'EU', url: 'https://csp.eu.infoblox.com' },
  { realm: 'au', label: 'Sydney', url: 'https://csp.au.infoblox.com' },
  { realm: 'stage', label: 'Stage', url: 'https://stage.csp.infoblox.com' },
];
const realms = () => S.health?.realms?.length ? S.health.realms : REALMS_FALLBACK;
const realmByKey = k => realms().find(r => r.realm === k);
const realmByUrl = u => realms().find(r => r.url === String(u || '').replace(/\/$/, ''));
const realmText = r => r ? `${r.label} · ${r.url.replace('https://', '')}` : '—';
const portalText = url => { const r = realmByUrl(url); return r ? realmText(r) : (url || '—'); };
const ENT_META = {
  'Controller workspace': { ico: 'folder', api: 'Local workspace ownership and 0700 permissions', desc: 'Isolated per-SE workspace' },
  'Controller disk': { ico: 'server', api: 'Free space for the workspace', desc: 'At least 0.5 GiB free' },
  'Controller memory': { ico: 'server', api: '/proc/meminfo MemAvailable', desc: 'At least 0.25 GiB available' },
  'Infoblox portal': { ico: 'globe', api: 'infoblox.realm → one canonical HTTPS portal (redirects refused)', desc: 'The realm every API call goes to' },
  'Portal DNS resolution': { ico: 'globe', api: 'getaddrinfo(portal host)', desc: 'The portal hostname resolves' },
  'Portal HTTPS and TLS': { ico: 'shield', api: 'HTTPS GET / without the API key; certificate verified', desc: 'TLS to the portal is trusted' },
  'Infoblox authentication': { ico: 'key', api: 'GET /api/universalinfra/v1/endpoints', desc: 'The Infoblox Portal accepts the API key' },
  'NIOS-XaaS API access': { ico: 'cloud', api: 'GET /api/universalinfra/v1/endpoints', desc: 'The key may manage Universal Infrastructure (NIOS-XaaS)' },
  'Licences and entitlements': { ico: 'list', api: 'No verified licensing API', desc: 'Shown as unverified: API access is not proof of a licence' },
  'Threat Defense security policy': { ico: 'shield', api: 'GET /api/atcfw/v1/security_policies', desc: 'The selected security policy exists' },
  'DNS API access': { ico: 'globe', api: 'GET /api/ddi/v1/dns/view', desc: 'Universal DDI DNS configuration' },
  'DHCP / IPAM API access': { ico: 'plug', api: 'GET /api/ddi/v1/ipam/ip_space', desc: 'IP spaces, subnets and ranges' },
  'Asset Insights API access': { ico: 'users', api: 'POST /api/v1/assets/search', desc: 'Discovered device inventory' },
  'TIDE API access': { ico: 'bug', api: 'GET /tide/api/data/threats/state', desc: 'Active threat intelligence indicators' },
  'Traffic helpers': { ico: 'plug', api: 'dras (UDP 67) · ibdemo-dnssend (raw socket) — no packets sent', desc: 'Capability-scoped DHCP and spoof-DNS senders' },
  'Traffic path from this controller': { ico: 'router', api: 'EC2 metadata · ec2:DescribeInstanceAttribute (sourceDestCheck)', desc: 'Traffic leaves from this runtime on the controller' },
  'AWS identity': { ico: 'server', api: 'sts:GetCallerIdentity', desc: 'Controller IAM role' },
  'Shared VPC, subnet and route table': { ico: 'server', api: 'ec2:DescribeVpcs / Subnets / RouteTables', desc: 'Administrator-managed shared network' },
  'Shared VGW attached to the VPC': { ico: 'router', api: 'ec2:DescribeVpnGateways', desc: 'Shared virtual private gateway' },
  'VPN connections on the shared VGW': { ico: 'router', api: 'ec2:DescribeVpnConnections (vpn-gateway-id)', desc: 'Room for two more VPNs on the shared gateway (10 per VGW by default)' },
  'Free service networks and tunnel ranges': { ico: 'list', api: 'Tagged AWS resources across all realms', desc: 'Address space left for a new deployment' },
  'EC2 permissions (dry run)': { ico: 'key', api: 'EC2 DryRun: CreateCustomerGateway, CreateSecurityGroup', desc: 'IAM allows the deployment actions' },
  'VPN and customer gateway quotas': { ico: 'server', api: 'servicequotas:ListServiceQuotas', desc: 'Room for two more VPNs and gateways' },
};
const STATE_WORD = { pass: 'Pass', fail: 'Fail', unverified: 'Unverified', skipped: 'Skipped' };
const cstate = c => c.state || (c.ok === true ? 'pass' : c.ok === false ? 'fail' : 'unverified');
const PHASES = [
  { key: 'planned', title: 'Plan & allocate', desc: 'Reserve a dedicated service /24 and two tunnel inside /30s, then discover the shared VPC, subnet and route tables.', tech: 'deployment-state/<id>.json · phase=planned' },
  { key: 'csp-ready', title: 'NIOS-XaaS service', desc: 'Create the universal service, endpoint and Cloud VPN access location in the Infoblox Portal, then wait for the two PoP tunnel IPs.', tech: 'POST /api/universalinfra/v1/consolidated/configure' },
  { key: 'aws-vpn-ready', title: 'AWS site-to-site VPN', desc: 'Create one customer gateway per PoP, plus two VPN connections on the shared virtual private gateway.', tech: 'ec2:CreateCustomerGateway · ec2:CreateVpnConnection' },
  { key: 'client-ready', title: 'Route propagation', desc: 'Enable route propagation from the shared VGW so the VPC, and this runtime on the controller, reach the NIOS-XaaS service IP. Demo traffic runs from this runtime; a dedicated client EC2 is launched only when the administrator enables it.', tech: 'ec2:EnableVgwRoutePropagation' },
  { key: 'csp-tunnels-updated', title: 'Tunnel endpoints & services', desc: 'Point the CSP tunnels at the AWS outside IPs, and enable the DNS, DHCP and Threat Defense capabilities.', tech: 'consolidated/configure (UPDATE)' },
  { key: 'ready', title: 'IPsec + BGP up', desc: 'Wait for both IPsec tunnels to come UP, BGP to establish and routes to be learned. Only then is the demo READY.', tech: 'VgwTelemetry: Status=UP · AcceptedRouteCount > 0' },
];
const REGIONS = ['us-east-1', 'us-east-2', 'us-west-1', 'us-west-2', 'ca-central-1', 'sa-east-1', 'eu-west-1', 'eu-west-2', 'eu-west-3', 'eu-central-1', 'eu-north-1', 'eu-south-1', 'me-central-1', 'ap-south-1', 'ap-southeast-1', 'ap-southeast-2', 'ap-northeast-1', 'ap-northeast-2'];
const CFG_GROUPS = [
  { title: 'Infoblox Cloud', ico: 'cloud', sub: 'Where the NIOS-XaaS service is created', fields: [
    ['infoblox.realm', 'Infoblox realm', 'select', { options: () => realms().map(r => [r.realm, realmText(r)]), help: 'The Infoblox Portal your tenant and API key belong to. Provisioning and all traffic APIs use this one portal.' }],
    ['infoblox.service_location', 'Service location', 'location', { help: 'Where NIOS-XaaS runs. Independent of the realm and of the AWS region; the choices come from the controller administrator.' }],
    ['infoblox.endpoint_size', 'Endpoint size', 'select', { options: [['S', 'S · small (demo)'], ['M', 'M · medium'], ['L', 'L · large']] }],
  ] },
  { title: 'AWS', ico: 'server', sub: 'Shared demo VPC and where demo traffic runs', fields: [
    ['platform.aws_region', 'AWS region', 'select', { options: REGIONS.map(r => [r, r]), help: 'The shared VPC/VGW and this deployment\'s VPNs live here.' }],
    ['platform.traffic_execution', 'Traffic runs from', 'select', { options: [['controller_container', 'This runtime on the controller (no client EC2)'], ['dedicated_client', 'Dedicated client EC2 per deployment']] }],
    ['platform.client_instance_type', 'Demo client instance type', 'text', { list: ['t3.micro', 't3.small', 't3.medium'] }],
  ] },
  { title: 'VPN & BGP', ico: 'sync', sub: 'Two redundant IPsec tunnels with dynamic routing', fields: [
    ['vpn.customer_gateway_asn', 'NIOS-XaaS side ASN', 'number', { help: 'BGP ASN advertised by NIOS-XaaS (the customer gateway).' }],
    ['vpn.aws_bgp_asn', 'AWS VGW ASN', 'number', { help: 'Amazon-side ASN of the shared virtual private gateway.' }],
  ] },
  { title: 'Services', ico: 'shield', sub: 'Capabilities enabled on the universal service', fields: [
    ['services.dns_enabled', 'DNS', 'bool', { help: 'DNS resolution on the service IP.' }],
    ['services.dhcp_enabled', 'DHCP', 'bool', { help: 'DHCP served from the same service IP.' }],
    ['services.threat_defense_enabled', 'Threat Defense', 'bool', { help: 'DNS firewall using the security policy below.' }],
    ['services.security_policy', 'Security policy', 'text', { help: 'Threat Defense policy name. It must already exist in the tenant.' }],
  ] },
  { title: 'DNS zones & DHCP ranges', ico: 'globe', sub: 'Optional: more zones and ranges next to the default ones', fields: [
    ['telemetry_integration.zones.extra', 'Extra DNS zones (optional)', 'text', { help: () => `Up to 4, comma-separated, for example corp.internal, lab.internal. Each one gets this deployment's ID in front (${shortId()}.corp.internal) and two demo records, next to the default zone ${shortId()}.acmesystems.com.` }],
    ['telemetry_integration.dhcp.extra_ranges', 'Extra DHCP ranges (optional)', 'text', { help: c => { const sc = c.dhcp_scope; return `Up to 4, comma-separated start-end${sc ? `, inside the scope ${sc.subnet}/${sc.cidr} and outside the default range ${sc.range_start}-${sc.range_end}` : ''}, for example ${sc ? `${sc.subnet.replace(/\.0$/, '')}.150-${sc.subnet.replace(/\.0$/, '')}.160` : '10.10.1.150-10.10.1.160'}. Not the relay address${sc ? ` ${sc.relay}` : ''}.`; } }],
  ] },
];
const CFG_ADVANCED = [
  // Demo traffic defaults: they work as shipped, so SEs need not see them (step 5 can still change device identity per run).
  ['telemetry_integration.dns_source_mode', 'Default device identity', 'select', { options: [['edns', 'edns · EDNS client-subnet (default)'], ['spoof', 'spoof · source IP = device IP'], ['direct', 'direct · controller IP'], ['bind', 'bind · local IP aliases']], help: 'How each demo DNS query is tied to a device. Spoof needs the controller\'s source/destination check turned off.' }],
  ['telemetry_integration.tide_limit', 'TIDE threat domains to fetch', 'number', {}],
  ['telemetry_integration.max_assets', 'Max Asset Insights devices', 'number', { help: '0 = whole inventory.' }],
  ['platform.shared_vpc.cidr', 'Shared VPC CIDR', 'text', {}],
  ['platform.shared_vpc.client_subnet_cidr', 'Client subnet CIDR', 'text', {}],
  ['platform.service_network_pool.cidr', 'Service network pool', 'text', { help: 'Each deployment takes one prefix from this pool.' }],
  ['platform.service_network_pool.prefix', 'Service network prefix', 'number', {}],
  ['infoblox.provision_timeout_seconds', 'Provision timeout (s)', 'number', {}],
  ['infoblox.poll_interval_seconds', 'Poll interval (s)', 'number', {}],
  // DHCP scope: derived per deployment from the relay (this controller), so the SE does not set it. An administrator
  // value is used only when it contains the relay; otherwise the controller's subnet is used (shown in step 4).
  ['telemetry_integration.dhcp.subnet', 'DHCP scope override: subnet', 'text', { help: 'Normally derived automatically from the controller\'s subnet (see step 4). Used only if it contains the relay address.' }],
  ['telemetry_integration.dhcp.cidr', 'DHCP scope override: prefix length', 'number', {}],
  ['telemetry_integration.dhcp.range_start', 'DHCP scope override: range start', 'text', {}],
  ['telemetry_integration.dhcp.range_end', 'DHCP scope override: range end', 'text', {}],
  ['telemetry_integration.dhcp.lease_hours', 'DHCP lease time (hours)', 'number', { help: 'Lease time set on the demo subnet, so leases stay visible in the Infoblox Portal. Default 8; 1 to 168; 0 keeps the server default. Applied by the next mapping or DHCP run.' }],
  ['telemetry_integration.dhcp.relay_agent_ip', 'DHCP relay address (blank = this controller)', 'text', { help: 'DHCP cannot cross the VPN as a broadcast, so the controller relays it. Detected automatically.' }],
];
const SCENARIOS = [
  { id: 'normal-dns', desc: 'Baseline realistic DNS only; no threat domains.', ratio: 0, mult: 1 },
  { id: 'blocked-domain', desc: 'Queries for domains your policy is expected to block.', ratio: 1, mult: 1 },
  { id: 'suspicious-domain', desc: 'Domains your policy flags as suspicious (A, AAAA, TXT).', ratio: 1, mult: 1 },
  { id: 'mixed-workload', desc: 'Mostly normal DNS with a minority of threat domains.', ratio: 0.2, mult: 1 },
];
const QTYPES = ['A', 'AAAA', 'PTR', 'TXT', 'MX', 'CNAME', 'SRV', 'NS'];
const MAX_QPS = 200;
const EXIT_ATTENTION = 3; // backend: stopped in a resumable attention state (BGP not up, CSP cleanup pending)

/* ------------------------------------------------------------------ state + API */
const S = {
  mode: null, health: null, ws: null, state: null, stateErr: null, cfg: null, cfgDirty: false, svcDraft: null,
  install: null, workspaces: [], active: 'install', lastJob: null, busy: new Set(), reverifying: false,
  dns: { profile: 'normal', types: new Set(['A', 'AAAA']), mode: null }, td: { scenario: 'mixed-workload', mode: null }, dhcp: { op: 'request' },
  insights: null, devFilter: '',
  ipam: undefined, ipamErr: null, ipamCh: '01', ipamDue: false,
};

// Workspace access codes (portal mode): issued once when a workspace is created, kept only in this browser.
const codes = {
  all() { try { return JSON.parse(store.get('ib.codes') || '{}'); } catch { return {}; } },
  get(ws) { return this.all()[ws] || ''; },
  set(ws, code) { const c = this.all(); if (code) c[ws] = code; else delete c[ws]; store.set('ib.codes', JSON.stringify(c)); },
};
// Administrator view (portal mode). With Infoblox SSO it follows the administrator list; otherwise the controller's
// administrator code (demo-workspace admin-code), kept for this browser tab only and checked by the portal on every call.
const adminCode = {
  get() { try { return sessionStorage.getItem('ib.adminCode') || ''; } catch { return ''; } },
  set(v) { try { v ? sessionStorage.setItem('ib.adminCode', v) : sessionStorage.removeItem('ib.adminCode'); } catch { /* storage unavailable */ } },
};
const isAdmin = () => !!(S.health?.admin || S.cfg?.admin_edit);
async function api(path, { method = 'GET', body, code } = {}) {
  // X-Infoblox-Demo: required by both servers on POST; a foreign page cannot send it without a CORS preflight.
  const headers = { 'Content-Type': 'application/json', 'X-Infoblox-Demo': '1' };
  const m = path.match(/^\/api\/workspaces\/([^/]+)\//);
  if (m) headers['X-Infoblox-Demo-Code'] = codes.get(decodeURIComponent(m[1]));
  else if (path === '/api/workspaces' || path === '/api/workspaces/connect') headers['X-Infoblox-Demo-Codes'] = JSON.stringify(codes.all());
  if (code) headers['X-Infoblox-Demo-Code'] = code;
  if (adminCode.get()) headers['X-Infoblox-Demo-Admin-Code'] = adminCode.get();
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store' });
  let j = {};
  try { j = await r.json(); } catch { /* non-JSON */ }
  if (r.status === 401 && j.sign_in) toast('Your sign-in has expired. Reload the page to sign in again.', 'bad');
  if (!r.ok) { const e = new Error(j.error || `${r.status} ${r.statusText}`); e.status = r.status; e.data = j; throw e; }
  return j;
}
const base = () => S.mode === 'portal' ? (S.ws ? `/api/workspaces/${encodeURIComponent(S.ws)}` : null) : '/api';
function wsApi(path, opt) {
  const b = base();
  if (!b) return Promise.reject(new Error('Install or open a workspace first (step 1).'));
  return api(b + path, opt);
}

// Checks that only matter when new VPNs or networks are needed; an existing deployment being resumed already holds
// them (mirrors demo_web.RESUME_NOT_REQUIRED, which the backend enforces).
const RESUME_NOT_REQUIRED = new Set(['VPN connections on the shared VGW', 'Free service networks and tunnel ranges', 'VPN and customer gateway quotas']);
const failedChecks = r => (r?.checks || []).filter(c => c.scope === 'deployment' && cstate(c) === 'fail').map(c => c.name);
function derive() {
  const s = S.state || {}, r = s.readiness || null, d = s.deployment || null, j = s.job || null;
  const phase = d?.phase || null, running = !!j?.running;
  return {
    s, r, d, j, phase, running,
    deploying: running && j.action === 'deploy' && j.kind !== 'plan',
    // READY needs the backend's confirmation (live reconciliation or this session's deploy job), not just the saved phase.
    ready: phase === 'ready' && s.ready_verified !== false, unconfirmed: phase === 'ready' && s.ready_verified === false,
    attention: phase === 'bgp-attention',
    failed: !!(j && !j.running && j.action === 'deploy' && j.kind !== 'plan' && j.returncode != null && j.returncode !== 0 && j.returncode !== EXIT_ATTENTION),
    authed: !!s.credentials?.infoblox_api_key_configured,
    depReady: !!r?.deployment_ready, trafficReady: !!r?.traffic_ready,
    resumeBlockers: failedChecks(r).filter(n => !RESUME_NOT_REQUIRED.has(n)),
    rec: s.reconciliation?.state, cfgExists: !!s.config_exists, connected: !!S.state,
  };
}
// A local checkpoint exists but readiness has not (yet) reconciled it with AWS and Infoblox, so it is not shown as live.
function unverifiedBanner(x) {
  return banner('warn', 'key', 'Local record found, not yet verified',
    x.authed ? 'Run the access check in step 2 so the record can be reconciled with AWS and Infoblox.' : 'Validate the API key so the record can be reconciled with AWS and Infoblox.',
    '<button class="btn sm" data-goto="access">Go to step 2</button>');
}

/* ------------------------------------------------------------------ UI helpers */
function toast(msg, tone = '') {
  const el = document.createElement('div');
  el.className = `toast ${tone}`;
  el.innerHTML = `${ico(tone === 'bad' ? 'alert' : tone === 'warn' ? 'info' : 'check', 16)}<div>${msg}</div>`;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), tone === 'bad' ? 9000 : 5000);
}
function modal({ title, body, ok = 'Confirm', tone = 'primary', confirmText = null, icon = 'alert' }) {
  return new Promise(resolve => {
    const m = $('#modal'), okBtn = $('#mOk');
    $('#mTitle').textContent = title;
    $('#mBody').innerHTML = body + (confirmText ? `<label class="field"><span>Type <code>${esc(confirmText)}</code> to confirm</span><input type="text" id="mInput" autocomplete="off" spellcheck="false"></label>` : '');
    $('#mIco').className = `si ${tone === 'danger' ? 'bad' : 'ok'}`;
    $('#mIco').innerHTML = ico(icon, 14);
    okBtn.textContent = ok;
    okBtn.className = `btn ${tone === 'danger' ? 'danger solid' : 'primary'}`;
    okBtn.disabled = !!confirmText;
    const input = $('#mInput');
    if (input) { input.oninput = () => { okBtn.disabled = input.value.trim() !== confirmText; }; setTimeout(() => input.focus(), 50); }
    const close = v => { m.classList.remove('open'); okBtn.onclick = null; $('#mCancel').onclick = null; resolve(v); };
    okBtn.onclick = () => close(true);
    $('#mCancel').onclick = () => close(false);
    m.onclick = e => { if (e.target === m) close(false); };
    m.classList.add('open');
  });
}
async function busy(btn, text, fn) {
  if (!btn) return fn();
  const html = btn.innerHTML;
  S.busy.add(btn.id); btn.disabled = true; btn.innerHTML = `<span class="spin"></span>${esc(text)}`;
  try { return await fn(); }
  finally { S.busy.delete(btn.id); btn.innerHTML = html; btn.disabled = false; render(); }
}
const setHTML = (el, html) => { if (el && el._html !== html) { el._html = html; el.innerHTML = html; } };
const gate = (btn, disabled, why = '') => { if (!btn) return; btn.disabled = disabled || S.busy.has(btn.id); btn.title = disabled ? why : ''; };
const banner = (tone, icon, title, text = '', actions = '') =>
  `<div class="banner ${tone}"><div class="b-ico">${ico(icon, 16)}</div><div class="spacer"><b class="b-title">${title}</b>${text ? `<p>${text}</p>` : ''}${actions ? `<div class="row">${actions}</div>` : ''}</div></div>`;
const si = (st, label = '') => `<div class="si ${st}">${st === 'ok' ? ico('check', 14) : st === 'bad' || st === 'failed' ? ico('x', 14) : st === 'warn' ? '!' : st === 'run' ? '' : label}</div>`;
const fact = (k, v) => `<div class="fact"><b>${esc(k)}</b><span>${esc(Array.isArray(v) ? v.join(', ') || '—' : v)}</span></div>`;
function reportError(e, prefix = '') {
  const blockers = e?.data?.blockers;
  const extra = blockers?.length ? `<br><small>${blockers.map(b => esc(b.name)).join(' · ')}</small>` : (e?.data?.reconciliation?.detail ? `<br><small>${esc(e.data.reconciliation.detail)}</small>` : '');
  toast(`${prefix}${esc(e.message)}${extra}`, 'bad');
}

/* ------------------------------------------------------------------ navigation */
function buildRail() {
  $('#railSteps').innerHTML = STEPS.map((s, i) => `<button class="navstep" data-step="${s.id}"><span class="navnum">${i + 1}</span><span class="navtext"><b>${s.title}</b><span>${s.sub}</span></span></button>`).join('');
  $$('.navstep').forEach(b => b.onclick = () => go(b.dataset.step));
}
function go(step, { quiet = false } = {}) {
  if (step === 'params') step = 'access';   // services moved into step 2
  if (!STEPS.some(s => s.id === step)) step = 'install';
  const x = derive(), u = unlocked(x);
  if (!u[step]) {
    if (!quiet) toast(`${esc(STEPS.find(s => s.id === step).title)} opens when ${esc(LOCK_WHEN[step])}.`, 'warn');
    step = recommendedStep(x);
  }
  S.active = step;
  $$('.panel').forEach(p => p.classList.toggle('active', p.id === `p-${step}`));
  $$('.navstep').forEach(b => b.classList.toggle('active', b.dataset.step === step));
  try { history.replaceState(null, '', `#${step}`); } catch { /* sandboxed */ }
  window.scrollTo({ top: 0, behavior: 'smooth' });
  if (step === 'access' && !S.cfgDirty) loadConfig();
  if (step === 'access' && x.authed && !x.r) autoCheck();
  if (['discovery', 'services', 'traffic'].includes(step)) loadInsights().then(() => render());
}
function recommendedStep(x) {
  const u = unlocked(x);
  if (!u.access) return 'install';
  if (!u.provision) return 'access';
  if (!x.ready) return 'provision';
  return 'traffic';
}
// Each step opens only once the step before it has succeeded. A deployment that already exists in this workspace
// keeps steps 3-5 open after the key is validated, even if a check that only matters for a NEW deployment fails
// (for example a full shared VGW), so it can still be resumed or used.
const LOCK_WHEN = {
  access: 'a workspace is connected in step 1',
  provision: 'every deployment check passes and the services are saved in step 2',
  status: 'a deployment has been started in step 3',
  traffic: 'the deployment is DEMO READY (if it stopped, use Resume in step 3)',
  ipam: 'the API key is validated in step 1 and a deployment exists in this workspace',
};
function unlocked(x) {
  const st = stepStates(x), u = { install: true };
  u.access = st.install === 'done';
  u.params = u.access && x.authed && (x.depReady || !!x.d);
  u.provision = u.params && x.cfgExists;
  u.status = u.provision && (!!x.d || x.deploying || !!x.s.cleanup_pending);
  u.traffic = u.status && x.ready;
  u.ipam = u.access && x.authed && !!x.d;   // fixture names carry the deployment's short id
  return u;
}
function stepStates(x) {
  const inst = S.install;
  const st = {};
  st.install = S.mode === 'direct' ? 'done' : inst && !inst.done ? 'running' : inst?.error ? 'blocked' : (S.ws && x.connected) ? 'done' : '';
  st.access = x.depReady ? (x.cfgExists ? 'done' : 'attention') : (x.authed && x.d) ? 'attention' : x.r ? 'blocked' : '';
  st.provision = x.ready ? 'done' : x.deploying ? 'running' : x.d ? 'attention' : '';
  st.status = x.ready ? 'done' : x.attention ? 'attention' : x.deploying ? 'running' : (x.d || x.s.cleanup_pending) ? 'attention' : '';
  st.traffic = x.running && x.j.kind === 'traffic' ? 'running' : S.insights?.last_demo && x.ready ? 'done' : '';
  const iev = S.ipam?.evidence;
  st.ipam = x.running && x.j.action === 'uipam' ? 'running' : !iev ? '' : iev.steps?.some(t => t.status === 'failed') ? 'attention' : iev.run?.environment === 'tenant' && iev.run?.mode !== 'imported' ? 'done' : '';
  return st;
}
// "Continue" bar at the bottom of steps 1, 2, 4 and 5: the next step opens only when this one has succeeded.
function renderNext(x) {
  const u = unlocked(x), st = stepStates(x);
  $$('.nextbar').forEach(el => {
    const i = STEPS.findIndex(s => s.id === el.dataset.nextFor), nx = STEPS[i + 1];
    if (!nx) return;
    if (el.dataset.nextFor === 'access' && u.params) { setHTML(el, ''); el.hidden = true; return; }   // the Services form has its own Save and continue
    el.hidden = false;
    // "Complete" only when this step really is; a step in attention (e.g. BGP timeout in step 3) may still open the next one.
    const done = st[el.dataset.nextFor] === 'done';
    setHTML(el, u[nx.id]
      ? (done ? `<div class="nb-text">${ico('check', 16)}<span><b>Step ${i + 1} complete.</b> Next: ${esc(nx.title)}.</span></div><button class="btn primary" data-goto="${nx.id}">Continue to step ${i + 2}: ${esc(nx.title)} →</button>`
        : `<div class="nb-text">${ico('alert', 16)}<span><b>Step ${i + 1} needs attention.</b> You can still open ${esc(nx.title)}.</span></div><button class="btn" data-goto="${nx.id}">Open step ${i + 2}: ${esc(nx.title)} →</button>`)
      : `<div class="nb-text locked">${ico('lock', 16)}<span><b>Step ${i + 2}, ${esc(nx.title)}, is locked.</b> It opens when ${esc(LOCK_WHEN[nx.id])}.</span></div><button class="btn" disabled>Continue to step ${i + 2} →</button>`);
  });
}

/* ------------------------------------------------------------------ render: global */
function render() {
  const x = derive();
  document.body.classList.toggle('is-admin', isAdmin());
  renderTop(x); renderRail(x); renderInstall(x); renderAccess(x); renderProvision(x);
  renderStatus(x); renderDiscovery(x); renderServices(x); renderTraffic(x); renderConsole(x);
  renderSvcStatus(x); renderFullResult(x); renderModuleRuns(x); renderNext(x); renderMapping(x); renderIpam(x);
  $('#svcSection').classList.toggle('hidden', !unlocked(x).params);   // services open once the deployment checks pass
}
/* Step 4: this deployment's DNS zone and DHCP scope, mapped to its NIOS-XaaS service (state/mapping.json via `demo map`). */
const MAP_PILL = { ok: ['ok', 'Mapped'], warn: ['warn', 'Check'], failed: ['bad', 'Failed'], planned: ['', 'Planned'] };
function renderMapping(x) {
  const el = $('#mapping'); if (!el) return;
  const m = x.s.mapping, running = x.running && /^Map DNS zone/.test(x.j?.label || '');
  gate($('#mapBtn'), !x.ready || x.running, !x.ready ? 'Requires a DEMO READY deployment' : 'Another operation is running');
  $('#mapBtn').textContent = m ? 'Check mapping' : 'Map now';
  const card = (icon, title, st, rows, note) => { const [cls, word] = running ? ['run', 'Checking…'] : (MAP_PILL[st?.status] || ['', 'Not mapped yet']);
    return `<div class="card"><div class="card-head"><div class="row"><div class="ex-ico">${ico(icon)}</div><div><h3>${title}</h3><div class="sub">${esc(note)}</div></div></div><span class="pill ${cls}">${word}</span></div><div class="facts">${rows.join('')}</div>${st?.detail ? `<p class="small ${st.status === 'failed' ? 'bad-text' : 'muted'}" style="margin:10px 0 0">${esc(st.detail)}</p>` : ''}</div>`; };
  if (!x.ready) { setHTML(el, `<div class="empty" style="grid-column:1/-1"><b>Available once the deployment is DEMO READY</b>The DNS zone and DHCP scope are then mapped to this NIOS-XaaS automatically.</div>`); return; }
  const d = m?.dns, h = m?.dhcp;
  const recs = (d?.records || []).map(r => `${r.name} ${r.type} ${r.value}`).join(' · ');
  setHTML(el, card('globe', (d?.zones || []).length > 1 ? 'DNS zones' : 'DNS zone', d, [fact((d?.zones || []).length > 1 ? 'Zones' : 'Zone', (d?.zones || []).join(', ') || '—'), fact('Records', recs || '—'),
      fact('Served by', d?.served_by ? `${d.served_by} (${d.server})` : '—'), fact('Answering', d?.expected ? `${d.answered}/${d.expected} names authoritative` : '—')],
      (d?.zones || []).length > 1 ? 'Authoritative zones for this deployment only, on its NIOS-XaaS DNS service' : 'Authoritative zone for this deployment only, on its NIOS-XaaS DNS service')
    + card('plug', 'DHCP scope', h, [fact('IP space', h?.ip_space || '—'), fact('Scope', (h?.subnets || []).join(', ') || '—'), fact((h?.ranges || []).length > 1 ? 'Ranges' : 'Range', (h?.ranges || []).join(', ') || '—'),
      fact('Served by', h?.served_by ? `${h.served_by} (${h.server})` : '—'), fact('Relay (this controller)', h?.relay || '—')],
      (h?.ranges || []).length > 1 ? 'Own IP space, subnet and ranges, on its NIOS-XaaS DHCP service' : 'Own IP space, subnet and range, on its NIOS-XaaS DHCP service')
    + (m?.checked_at ? `<p class="small muted" style="grid-column:1/-1;margin:0">Last mapped and checked ${esc(when(m.checked_at))}. The DNS and DHCP tabs also confirm the mapping before they send.</p>` : ''));
}
function renderTop(x) {
  const ws = S.mode === 'portal' ? (S.ws || 'No workspace') : (S.health?.account?.name || S.health?.customer || 'Workspace');
  $('#wsChip').innerHTML = `${ico('building', 14)}${esc(ws)}`;
  const rec = S.workspaces.find(w => w.workspace === S.ws);
  const portal = x.s.portal || S.health?.portal;
  const realm = portal?.url ? realmByUrl(portal.url) : rec?.realm ? realmByKey(rec.realm) : null;
  $('#realmChip').innerHTML = `${ico('globe', 14)}${esc(realm ? realm.label : portal?.error ? 'Realm invalid' : 'Realm —')}`;
  $('#realmChip').title = realm ? `Infoblox Portal: ${realm.url}` : (portal?.error || 'Infoblox Portal realm');
  $('#realmChip').classList.toggle('hidden', S.mode === 'portal' && !S.ws);
  $('#idChip').innerHTML = `${ico('user', 14)}${esc(x.s.se_identity || S.health?.se_identity || (S.mode === 'portal' ? 'Workspace manager' : '…'))}`;
  let tone = '', label = 'No deployment';
  if (!S.health) { tone = 'bad'; label = 'Backend offline'; }
  else if (S.stateErr && S.ws) { tone = 'bad'; label = 'Workspace unreachable'; }
  else if (x.running) { tone = 'run'; label = x.j.label || x.j.action; }
  else if (x.ready) { tone = 'ok'; label = 'Demo ready'; }
  else if (x.unconfirmed) { tone = 'warn'; label = 'Not confirmed live'; }
  else if (x.attention) { tone = 'warn'; label = 'Connectivity attention'; }
  else if (x.failed && x.d) { tone = 'bad'; label = 'Deploy failed · resumable'; }
  else if (x.d) { tone = 'warn'; label = 'Resumable'; }
  else if (x.rec === 'stale') { tone = 'warn'; label = 'Stale local state'; }
  else if (S.mode === 'portal' && !S.ws) label = 'Select workspace';
  else if (!x.authed) label = 'Key required';
  const p = $('#statusPill');
  p.className = `pill ${tone}`;
  p.innerHTML = `<span class="dot"></span><span>${esc(label)}</span>`;
}
function renderRail(x) {
  const st = stepStates(x), u = unlocked(x);
  $$('.navstep').forEach((b, i) => {
    const s = st[b.dataset.step], open = u[b.dataset.step];
    b.className = `navstep ${s} ${open ? '' : 'locked'} ${b.dataset.step === S.active ? 'active' : ''}`;
    b.setAttribute('aria-disabled', String(!open));
    b.title = open ? '' : `Opens when ${LOCK_WHEN[b.dataset.step]}`;
    $('.navnum', b).innerHTML = s === 'done' ? ico('check', 14) : s === 'blocked' ? ico('x', 14) : s === 'attention' ? '!' : String(i + 1);
  });
  const done = Object.values(st).filter(v => v === 'done').length;
  $('#railProgress').style.width = `${Math.round(done / STEPS.length * 100)}%`;
}

/* ------------------------------------------------------------------ 1 install */
function renderInstall() {
  const portal = S.mode === 'portal';
  $('#installFormCard').classList.toggle('hidden', !portal);
  $('#wsListCard').classList.toggle('hidden', !portal);
  $('#directCard').classList.toggle('hidden', portal);
  if (!portal) {
    const pv = S.state?.portal || S.health?.portal;
    $('#directFacts').innerHTML = fact('SE identity', S.health?.se_identity) + fact('Infoblox account', acctText(S.health?.account) || S.health?.customer || 'Set when the API key is validated') + fact('Workspace', S.health?.workspace)
      + fact('Infoblox portal', pv?.error ? `Invalid: ${pv.error}` : `${portalText(pv?.url)}${pv?.pinned ? ' (fixed at install)' : ''}`);
  } else {
    const sel = $('#wsRealm');
    if (sel && sel.options.length <= 1) sel.insertAdjacentHTML('beforeend', realms().map(r => `<option value="${esc(r.realm)}">${esc(realmText(r))}</option>`).join(''));
    const existing = S.workspaces.find(w => w.workspace === ($('#wsName').value || '').trim().toLowerCase());
    $('#wsRealmHelp').textContent = existing
      ? (existing.realm ? `Existing workspace: stays on ${realmText(realmByKey(existing.realm))}. Create a new workspace for a different realm.` : 'Existing workspace created before realm selection: it keeps the portal in its config.yaml (see step 2).')
      : 'Fixed for the life of the workspace. Every API call (provisioning and traffic) goes to this portal only. An existing workspace keeps its realm; create a new workspace for a different one.';
  }
  const inst = S.install;
  const defs = (S.health?.install_steps || [
    { key: 'docker', label: 'Docker daemon accessible', command: 'docker info' }, { key: 'runtime', label: 'Isolated runtime directory ready', command: 'mkdir -m 700' },
    { key: 'image', label: 'Demo image available', command: 'docker build' }, { key: 'container', label: 'Isolated container started', command: 'docker run' },
    { key: 'health', label: 'Backend API healthy', command: 'GET /api/health' }, { key: 'setup', label: 'Demo workspace initialized', command: 'demo setup' }]);
  const steps = inst?.steps || defs.map(d => ({ ...d, status: (!portal || (S.ws && S.state)) ? 'ok' : 'pending', detail: (!portal || (S.ws && S.state)) ? 'Installed' : '' }));
  setHTML($('#installSteps'), steps.map((s, i) => {
    const cls = s.status === 'ok' ? 'ok' : s.status === 'failed' ? 'failed' : s.status === 'running' ? 'run' : '';
    return `<li class="${cls}">${si(cls === 'failed' ? 'bad' : cls, i + 1)}<div class="st-body"><b>${esc(s.label)}</b><span class="cmd">${esc(s.command)}</span>${s.detail ? `<div class="det">${esc(s.detail)}</div>` : ''}</div>${s.elapsed != null ? `<span class="st-time">${s.elapsed}s</span>` : ''}</li>`;
  }).join(''));
  const pill = $('#installPill'), sub = $('#installSub');
  if (inst && !inst.done) { pill.className = 'pill run'; pill.innerHTML = '<span class="dot"></span>Running'; sub.textContent = `Installing ${inst.workspace} · ${fmtDur(Date.now() / 1000 - inst.started)}`; }
  else if (inst?.error) { pill.className = 'pill bad'; pill.textContent = 'Failed'; sub.textContent = inst.error; }
  else if (!portal || (S.ws && S.state)) { pill.className = 'pill ok'; pill.textContent = 'Ready'; sub.textContent = portal ? `Workspace ${S.ws} is running` : 'Running inside the demo container'; }
  else { pill.className = 'pill'; pill.textContent = 'Idle'; sub.textContent = S.ws && S.stateErr ? `Workspace ${S.ws}: ${S.stateErr}` : 'Waiting to start'; }
  $('#installLogBox').classList.toggle('hidden', !inst);
  if (inst) { const pre = $('#installLog'); const txt = (inst.log || []).join('\n') || 'No output yet.'; if (pre.textContent !== txt) { pre.textContent = txt; pre.scrollTop = pre.scrollHeight; } }
  gate($('#installBtn'), !!(inst && !inst.done), 'Installer already running');
  if (portal) {
    const sub = $('#wsListSub'); if (sub) sub.textContent = S.health?.auth === 'verified-access' ? `Your inventory: every workspace you own${S.health?.user ? ` as ${S.health.user}` : ''}, one per POC account, with its deployment and expiry.` : 'Your inventory: workspaces this browser holds an access code for, one per POC account, with its deployment and expiry. Open others with their code below.';
    setHTML($('#wsList'), S.workspaces.length ? S.workspaces.map(wsRow).join('')
      : '<div class="empty"><b>No workspaces in this browser yet</b>Create one above, or open an existing one with its access code below.</div>');
  }
}
function acctText(a) { return a ? (a.name || '') + (a.name && a.id ? ` (${a.id})` : (a.id || '')) : ''; }
// One inventory row: the Infoblox account (from the API key), then the workspace, realm and its deployment's phase and expiry.
function wsRow(w) {
  const d = (w.deployments || [])[0], more = (w.deployments || []).length - 1;
  const exp = !d ? '' : d.expiry === 'expired' ? '<span class="pill bad">Expired</span>' : d.expiry === 'due-soon' ? `<span class="pill warn">Expires in ${esc(Math.max(0, Math.round(d.hours_left)))} h</span>` : d.expires_at ? `<span class="faint">expires ${esc(d.expires_at.slice(0, 10))}</span>` : '';
  const dep = d ? `${esc(d.deployment_id)} · ${esc(d.phase === 'ready' ? 'DEMO READY' : d.phase || 'unknown')}${d.service_location ? ' · ' + esc(d.service_location) : ''}${more > 0 ? ` · +${more} more` : ''} ${exp}` : 'No deployment yet';
  const title = w.account_label || w.customer || 'Account not known yet: validate the API key';
  return `<div class="ws ${w.workspace === S.ws ? 'on' : ''}"><div class="si ${w.status === 'running' ? 'ok' : ''}">${w.status === 'running' ? ico('check', 14) : ico('box', 14)}</div><div class="spacer"><b>${esc(title)}</b><span>${esc(w.workspace)}${w.account?.id && w.account?.name ? ' · account ' + esc(w.account.id) : ''} · ${esc(w.realm ? realmByKey(w.realm)?.label || w.realm : 'realm from config')} · ${esc(w.status || 'unknown')}</span><span>${dep}</span></div>${w.workspace === S.ws ? '<span class="pill ok">Selected</span>' : `<button class="btn sm" data-open="${esc(w.workspace)}">${w.status === 'running' ? 'Open' : 'Start & open'}</button>`}</div>`;
}
async function loadWorkspaces() {
  if (S.mode !== 'portal') return;
  try { S.workspaces = (await api('/api/workspaces')).workspaces || []; } catch { S.workspaces = []; }
}
async function startInstall(name, customer, realm) {
  name = (name || '').trim(); customer = (customer || '').trim(); realm = realm || '';
  if (!name) { toast('Enter the workspace name.', 'warn'); return; }
  const existing = S.workspaces.find(w => w.workspace === name.toLowerCase());
  if (!existing && !realm) { toast('Select the Infoblox realm (US, EU, Sydney or Stage) for the new workspace.', 'warn'); $('#wsRealm')?.focus(); return; }
  if (existing?.realm && realm && existing.realm !== realm) {
    toast(`Workspace <b>${esc(existing.workspace)}</b> is installed for ${esc(realmByKey(existing.realm)?.label || existing.realm)}. Use a new workspace name for ${esc(realmByKey(realm)?.label || realm)}.`, 'warn'); return;
  }
  try {
    S.install = await api('/api/workspaces/install', { method: 'POST', body: { workspace: name, customer, ...(realm ? { realm } : {}) }, code: codes.get(name.toLowerCase()) });
    if (S.install.access_code) { codes.set(S.install.workspace, S.install.access_code); showAccessCode(S.install.workspace, S.install.access_code); delete S.install.access_code; }
    toast(`Installer started for <b>${esc(S.install.workspace)}</b>`);
    render(); schedule(500);
  } catch (e) { reportError(e, 'Installer: '); }
}
// Step 1: API key + realm only. The backend reads the key's account, picks (or creates) that account's workspace and
// hands the key to it; a running workspace is reopened at once, otherwise the installer runs.
async function connectAccount() {
  const keyEl = $('#connKey'), key = (keyEl.value || '').trim(), realm = $('#wsRealm').value, name = ($('#wsName').value || '').trim().toLowerCase();
  if (!key) { toast('Paste the Infoblox API key of the POC account.', 'warn'); keyEl.focus(); return; }
  if (!realm) { toast('Select the Infoblox realm (US, EU, Sydney or Stage) the account lives in.', 'warn'); $('#wsRealm').focus(); return; }
  await busy($('#installBtn'), 'Reading the account…', async () => {
    try {
      const r = await api('/api/workspaces/connect', { method: 'POST', body: { infoblox_api_key: key, realm, ...(name ? { workspace: name } : {}) } });
      keyEl.value = '';
      if (r.warning) toast(r.warning, 'warn');
      const who = r.account ? `<b>${esc(acctText(r.account))}</b>` : `<b>${esc(r.workspace)}</b>`;
      if (r.opened) { toast(`Connected to ${who}. Workspace <b>${esc(r.workspace)}</b> reopened with the new key.`); await loadWorkspaces(); await selectWorkspace(r.workspace, true); go('access'); autoCheck(); return; }
      S.install = r;
      if (r.access_code) { codes.set(r.workspace, r.access_code); showAccessCode(r.workspace, r.access_code); delete S.install.access_code; }
      toast(`Account ${who}: setting up workspace <b>${esc(r.workspace)}</b>`);
      render(); schedule(500);
    } catch (e) { reportError(e, e.status === 401 ? 'API key refused: ' : 'Connect: '); }
  });
}
function showAccessCode(ws, code) {
  modal({ title: `Access code for ${ws}`, ok: 'I have saved it', icon: 'key',
    body: `<p>This code is the only way to open <b>${esc(ws)}</b> from another browser or computer. It is shown <b>once</b> and stored only in this browser.</p>
      <p><code class="mono" style="font-size:16px;user-select:all">${esc(code)}</code> <button class="btn sm" id="copyCode" type="button">Copy</button></p>
      <p class="faint">Lost it? The controller administrator can issue a new one with <code>demo-workspace issue-code ${esc(ws)}</code>.</p>` });
  setTimeout(() => { const b = $('#copyCode'); if (b) b.onclick = () => navigator.clipboard?.writeText(code).then(() => toast('Access code copied'), () => toast('Copy failed: select the code and copy it', 'warn')); }, 0);
}
async function openWithCode(name, code) {
  name = (name || '').trim().toLowerCase(); code = (code || '').trim();
  if (!name || !code) { toast('Enter the workspace name and its access code.', 'warn'); return; }
  try {
    await api(`/api/workspaces/${encodeURIComponent(name)}/health`, { code });
    codes.set(name, code); await loadWorkspaces(); await selectWorkspace(name); $('#openCode').value = '';
  } catch (e) { reportError(e, e.status === 401 ? 'Wrong access code or unknown workspace: ' : 'Open: '); }
}
async function pollInstall() {
  const inst = S.install;
  if (!inst || inst.done) return;
  try {
    S.install = await api(`/api/workspaces/${encodeURIComponent(inst.workspace)}/install`);
    if (S.install.done) {
      if (S.install.error) toast(`Installer failed: ${esc(S.install.error)}`, 'bad');
      else {
        const keyed = (S.install.steps || []).some(s => s.key === 'apikey' && s.status === 'ok');
        toast(`Workspace <b>${esc(S.install.workspace)}</b> is ready${keyed ? '. Checking access…' : ''}`); await selectWorkspace(S.install.workspace, true); go('access');
        if (keyed) autoCheck();
      }
      loadWorkspaces();
    }
  } catch { /* transient */ }
}
async function selectWorkspace(name, quiet) {
  S.ws = name; store.set('ib.ws', name); S.state = null; S.cfg = null; S.svcDraft = null; S.lastJob = null;
  await refresh(); await loadConfig();
  if (!quiet) toast(`Opened workspace <b>${esc(name)}</b>`);
}

/* ------------------------------------------------------------------ 2 access */
function renderAccess(x) {
  // The key comes from step 1; the key field shows only if the workspace no longer holds it (e.g. after a restart).
  $('#keyCard').classList.toggle('hidden', !base() || x.authed);
  gate($('#recheckBtn'), !base() || !x.authed || !!S.autoChecking, S.autoChecking ? 'Checking…' : 'Connect the account first');
  $('#credState').innerHTML = x.authed
    ? `<span style="color:var(--ok)">✓ API key configured for this backend session.</span> Re-enter it only to switch keys. It is held in memory, never stored.`
    : 'The key is kept in backend memory for this session only. It is never written to config, state, logs or browser storage.';
  gate($('#validateBtn'), !base(), 'Install or open a workspace first');
  const r = x.r, sum = $('#accessSummary'), pill = $('#readyPill');
  if (!base()) { sum.innerHTML = banner('warn', 'box', 'No workspace selected', 'Install or open a workspace in step 1 first.', '<button class="btn sm" data-goto="install">Go to step 1</button>'); }
  else if (S.autoChecking) { sum.innerHTML = banner('run', 'sync', 'Checking access…', 'Read-only checks of the Infoblox APIs and the shared AWS connection. This can take up to a minute.'); }
  else if (!r) { sum.innerHTML = x.authed ? banner('', 'info', 'Not checked yet', 'Select <b>Check again</b> to run the access check.') : banner('warn', 'key', 'API key needed', 'Paste the API key above to continue.'); }
  else {
    const checks = r.checks || [];
    const okc = a => a.filter(c => cstate(c) === 'pass').length;
    const t = new Date((r.checked_at || 0) * 1000);
    // SEs see the four rows only; the per-check list (IDs, HTTP codes, IAM actions) is for the administrator.
    const admin = isAdmin();
    setHTML(sum, checkGroups(checks) + `<p class="small faint" style="margin:8px 0 0">Checked ${esc(t.toLocaleTimeString())}${admin ? ` · ${okc(checks)} of ${checks.length} checks passed` : ''}. Only a failed check blocks deployment.</p>`);
    $('#allChecksSum').textContent = `Show all ${checks.length} checks (administrator)`;
  }
  $('#allChecks').classList.toggle('hidden', !r || !isAdmin());
  if (!r) { pill.className = 'pill'; pill.textContent = 'Not checked'; setHTML($('#entGrid'), Object.entries(ENT_META).map(([n, m]) => entCard({ name: n, state: 'pending', detail: m.desc, scope: /^(Asset Insights|TIDE|DNS API|DHCP|Traffic helpers|Traffic path)/.test(n) ? 'traffic' : 'deployment' })).join('')); }
  else {
    pill.className = `pill ${r.deployment_ready ? 'ok' : 'bad'}`;
    pill.textContent = r.deployment_ready ? (r.traffic_ready ? 'Deploy + traffic ready' : 'Deploy ready') : 'Deployment blocked';
    setHTML($('#entGrid'), (r.checks || []).map(entCard).join(''));
  }
  const rec = x.s.reconciliation;
  const recMap = { verified: ['ok', 'check', 'Saved deployment verified', 'The saved deployment was found in AWS and Infoblox, and this workspace owns it.'], partial: ['bad', 'alert', 'Saved deployment only partly verified', 'Only part of it could be verified remotely. Resume and Deploy new stay blocked until the ownership issue is resolved.'], stale: ['warn', 'info', 'Stale local record', 'The local record does not match an owned active deployment. It will not be resumed.'] };
  const m = recMap[rec?.state];
  $('#reconBox').innerHTML = m ? banner(m[0], m[1], m[2], `${m[3]}<br><small class="mono">${esc(rec.detail)}</small>`) : '';
}
/* Step 2 summary: four plain-language rows instead of every probe. Failed checks open automatically under their row;
 * the full list stays one click away. Checks that can never be verified (licensing, unreadable quotas) are notes, not warnings. */
const CHECK_GROUPS = [
  { title: 'Infoblox API key, portal and this controller', ico: 'key', names: ['Infoblox authentication', 'Infoblox portal', 'Portal DNS resolution', 'Portal HTTPS and TLS', 'Controller workspace', 'Controller disk', 'Controller memory'],
    ok: cs => { const p = cs.find(c => c.name === 'Infoblox portal'); return `API key valid · ${p ? esc(String(p.detail || '').split(' (')[0]) : 'portal reachable'} · controller has room`; } },
  { title: 'NIOS-XaaS, DNS, DHCP and Threat Defense', ico: 'cloud', names: ['NIOS-XaaS API access', 'Licences and entitlements', 'DNS API access', 'DHCP / IPAM API access', 'Threat Defense security policy'],
    ok: () => 'The key can create the service and manage its DNS zone, DHCP scope and security policy' },
  { title: 'AWS shared network and VPN room', ico: 'router', names: ['AWS identity', 'Shared VPC, subnet and route table', 'Shared VGW attached to the VPC', 'VPN connections on the shared VGW', 'Free service networks and tunnel ranges', 'EC2 permissions (dry run)', 'VPN and customer gateway quotas'],
    ok: cs => { const v = cs.find(c => c.name === 'VPN connections on the shared VGW'), m = String(v?.detail || '').match(/(\d+)\/(\d+) VPN/); const n = String(v?.detail || '').match(/needs (\d+) more/); return `Shared network ready${m ? ` · VPN gateway ${m[1]} of ${m[2]} slots used by other deployments, this deployment needs ${n ? n[1] : 2} more` : ''}`; } },
  { title: 'Demo traffic', ico: 'wave', names: ['Asset Insights API access', 'TIDE API access', 'Traffic helpers', 'Traffic path from this controller'],
    ok: () => 'Devices, threat intelligence and traffic senders available from this controller' },
];
const INFO_ONLY = new Set(['Licences and entitlements', 'VPN and customer gateway quotas']);
// What an amber traffic check means for the demo, worded from the probe's real reason (HTTP code or network error).
const ATTN_API = {
  'TIDE API access': { what: 'Threat intelligence (TIDE)', effect: 'Threat Defense scenarios that need TIDE domains (blocked-domain, suspicious-domain) are skipped', retry: 'The traffic run fetches TIDE again with a longer timeout and retries, so those scenarios may still run.' },
  'Asset Insights API access': { what: 'Device inventory (Asset Insights)', effect: 'DNS and Threat Defense traffic are skipped; DHCP still runs', retry: 'The traffic run discovers devices again, so DNS and Threat Defense may still run.' } };
function attnReason(c) {
  const a = ATTN_API[c.name]; if (!a) return null;
  const d = String(c.detail || ''), code = (d.match(/^HTTP (\d{3})/) || [])[1];
  if (code === '403') return `${a.what}: access denied for this key (HTTP 403). The key's role or tenant does not allow this API, so ${a.effect}. Ask the tenant administrator for access.`;
  if (code === '404') return `${a.what}: not available at this realm's portal (HTTP 404), so ${a.effect}. Check the realm in step 2.`;
  if (Number(code) >= 500) return `${a.what}: the service did not answer (HTTP ${code}). ${a.retry}`;
  if (/^not reachable/.test(d)) return `${a.what}: no answer within the check's time limit (${esc(d.replace(/^not reachable:\s*/, ''))}). Access may be fine. ${a.retry}`;
  if (code) return `${a.what}: unexpected answer (HTTP ${code}). ${a.retry}`;
  return `${a.what} could not be checked. ${a.retry}`;
}
function checkGroups(checks) {
  const byName = Object.fromEntries(checks.map(c => [c.name, c]));
  const known = new Set(CHECK_GROUPS.flatMap(g => g.names));
  const groups = CHECK_GROUPS.map(g => ({ ...g, cs: g.names.map(n => byName[n]).filter(Boolean) }));
  const other = checks.filter(c => !known.has(c.name));
  if (other.length) groups.push({ title: 'Other checks', ico: 'list', cs: other, ok: () => 'Passed' });
  return `<div class="cgroups">${groups.filter(g => g.cs.length).map(g => {
    const fail = g.cs.filter(c => cstate(c) === 'fail'), attn = g.cs.filter(c => cstate(c) === 'unverified' && !INFO_ONLY.has(c.name));
    const st = fail.length ? 'bad' : attn.length ? 'warn' : 'ok';
    const line = fail.length ? `Blocked: ${fail.map(c => esc(c.name)).join(', ')}` : attn.length ? attn.map(c => attnReason(c) || esc(`${c.name}: ${String(c.detail || '').split('(')[0]}`)).join(' ') : g.ok(g.cs);
    const pill = st === 'bad' ? '<span class="pill bad">Fix needed</span>' : st === 'warn' ? '<span class="pill warn">Works, with a limit</span>' : '<span class="pill ok">Ready</span>';
    return `<div class="cgroup ${st}">${si(st === 'bad' ? 'bad' : st)}<div class="cg-body"><b>${g.title}</b><div class="det">${line}</div>${fail.length ? `<div class="grid g2" style="margin-top:10px">${fail.map(entCard).join('')}</div>` : ''}</div>${pill}</div>`;
  }).join('')}</div>`;
}
function entCard(c) {
  const m = ENT_META[c.name] || { ico: 'info', api: '' };
  // pass = confirmed; fail = blocks (deploy scope); unverified = could not be checked, shown but not blocking; skipped = not applicable.
  const k = c.state === 'pending' ? '' : cstate(c), st = { pass: 'ok', fail: 'bad', unverified: 'warn', skipped: '' }[k] || '';
  const detail = String(c.detail ?? '').length > 220 ? String(c.detail).slice(-220) : c.detail;
  const scope = c.scope === 'traffic' ? ['trf', 'Traffic'] : c.scope === 'info' ? ['trf', 'Info'] : ['dep', 'Deploy'];
  return `<div class="ent ${st}"><div class="ent-ico">${ico(m.ico, 20)}</div><div class="ent-body">
    <div class="ent-top"><b>${esc(c.name)}</b><span class="tag ${scope[0]}">${scope[1]}</span><span class="spacer"></span>${k ? `<small class="ent-state">${STATE_WORD[k]}</small>` : ''}${si(st || '', '·')}</div>
    <p title="${esc(c.detail)}">${esc(detail)}</p>${k === 'fail' && c.action ? `<div class="fix">→ ${esc(c.action)}</div>` : ''}${m.api ? `<div class="api">${esc(m.api)}</div>` : ''}</div></div>`;
}
async function validate() {
  const key = $('#apiKey').value.trim();
  const x = derive();
  if (!key && !x.authed) { toast('Paste the Infoblox API key first.', 'warn'); $('#apiKey').focus(); return; }
  await busy($('#validateBtn'), 'Checking entitlements…', async () => {
    try {
      if (key) {
        const c = await wsApi('/credentials', { method: 'POST', body: { infoblox_api_key: key } }); $('#apiKey').value = '';
        if (c?.warning) toast(c.warning, 'warn');   // unusual key shape, or why the account could not be read (never the key)
        if (c?.account) { toast(`Infoblox account: <b>${esc(acctText(c.account))}</b>. The workspace is labelled with it.`); loadWorkspaces(); }
      }
      const r = await wsApi('/readiness', { method: 'POST', body: {} });
      await refresh();
      toast(r.deployment_ready ? 'API key valid. All deployment prerequisites passed.' : 'Some access checks failed. See the cards below.', r.deployment_ready ? '' : 'warn');
    } catch (e) { reportError(e, 'Validation: '); }
  });
}
// Step 2 runs by itself: after step 1 hands the key over, and whenever step 2 opens without a result.
async function autoCheck() {
  if (!base() || S.autoChecking) return;
  S.autoChecking = true; render();
  try {
    const r = await wsApi('/readiness', { method: 'POST', body: {} });
    if (!r.deployment_ready) toast('Some access checks failed. See step 2.', 'warn');
  } catch (e) { reportError(e, 'Access check: '); }
  S.autoChecking = false; await refresh();
}
async function reverify() {
  if (S.reverifying) return;
  S.reverifying = true; render();
  try { await wsApi('/readiness', { method: 'POST', body: {} }); } catch { /* surfaced on next manual validate */ }
  S.reverifying = false; await refresh();
  maybeAutoPrepare();
}
// Once a deployment is confirmed READY, collect Asset Insights devices and TIDE threat domains without a click
// (read-only API calls; shown in the live console and interruptible). Once per deployment.
// After READY, once per deployment: first map its DNS zone and DHCP scope to the NIOS-XaaS service,
// then collect devices and threat domains. Only one job runs at a time, so the second starts on a later refresh.
async function maybeAutoPrepare() {
  const x = derive(), id = x.d?.deployment_id;
  if (!x.ready || x.running || !id) return;
  // The deploy maps in the backend; this is the fallback for deployments that became READY earlier, retried every 10 minutes.
  if (!x.s.mapping && Date.now() - (Number(store.get('ib.mapped.' + id)) || 0) > 600000) {
    store.set('ib.mapped.' + id, String(Date.now()));
    toast('Deployment ready: mapping its DNS zone and DHCP scope to this NIOS-XaaS.');
    try { await runAction('map', {}); } catch (e) { reportError(e, 'Mapping: '); }
    return;
  }
  if (S.insights?.discovery || store.get('ib.prepared.' + id)) return;
  store.set('ib.prepared.' + id, '1');
  toast('Collecting devices (Asset Insights) and threat domains (TIDE) for the demo.');
  try { await runAction('prepare', {}); } catch (e) { reportError(e, 'Discovery: '); }
}

/* ------------------------------------------------------------------ 3 params */
async function loadConfig() {
  if (!base()) { S.cfg = null; renderParams(); return; }
  try { S.cfg = await wsApi('/config'); S.cfgDirty = false; S.svcDraft = null; } catch (e) { S.cfg = { error: e.message }; }
  renderParams(); render();
}
// The deployment's short ID (last part of demo-<date>-<time>-<hex>) that prefixes its zones; '<id>' before deploying.
const shortId = () => { const d = S.state?.deployment?.deployment_id || S.state?.pending_plan?.deployment_id; return d ? d.split('-').pop() : '<id>'; };
function fieldHtml([key, label, type, opt], cfg) {
  const id = 'cf-' + key.replace(/\./g, '_');
  const v = cfg.values?.[key];
  const pinned = key === 'infoblox.realm' && !!cfg.realm_pinned;
  // AWS-side values are fixed by the shared environment; changing them here would only break the deployment.
  const admin = !!cfg.fields?.[key]?.admin && !cfg.admin_edit;
  const openLoc = key === 'infoblox.service_location' && !!cfg.location_open;   // nothing created yet: location may change
  const locked = pinned || admin || (cfg.locked && cfg.fields?.[key]?.locked && !openLoc);
  const lock = locked ? `<span class="lock" title="${pinned ? 'Fixed when the workspace was installed' : admin ? 'Managed by the controller administrator' : 'Locked while a deployment is active'}">${ico('lock', 13)}</span>` : '';
  if (typeof opt.help === 'function') opt = { ...opt, help: opt.help(cfg) };
  const helpText = pinned ? `Fixed to ${realmByKey(cfg.realm_pinned)?.label || cfg.realm_pinned} when this workspace was installed. Create a new workspace for another realm.`
    : admin ? `${opt.help ? opt.help + ' ' : ''}Managed by the controller administrator for the shared AWS environment.`
    : type === 'location' && !cfg.location_validated ? `${opt.help} No administrator list exists for this realm yet: type the exact name from the Infoblox Portal.` : opt.help;
  const help = helpText ? `<small class="help">${esc(helpText)}</small>` : '';
  if (type === 'location' && cfg.location_validated) {
    const opts = (cfg.locations || []).map(l => [l, l]);
    if (v && !cfg.locations.includes(v)) opts.unshift([v, `${v} (not in the administrator's list)`]);
    return `<label class="field"><span>${esc(label)}${lock}</span><select id="${id}" data-key="${key}" ${locked ? 'disabled' : ''}>${opts.map(o => `<option value="${esc(o[0])}" ${o[0] === v ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>${help}</label>`;
  }
  if (type === 'bool') return `<label class="field"><span>${esc(label)}</span><label class="switch"><input type="checkbox" id="${id}" data-key="${key}" data-type="bool" ${v ? 'checked' : ''} ${locked ? 'disabled' : ''}><span class="track"></span>${v ? 'Enabled' : 'Disabled'}</label>${help}</label>`;
  if (type === 'select') {
    const opts = [...(typeof opt.options === 'function' ? opt.options() : opt.options)];
    if (v != null && !opts.some(o => String(o[0]) === String(v))) opts.unshift([v, `${v} (current)`]);
    return `<label class="field"><span>${esc(label)}${lock}</span><select id="${id}" data-key="${key}" ${locked ? 'disabled' : ''}>${opts.map(o => `<option value="${esc(o[0])}" ${String(o[0]) === String(v) ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>${help}</label>`;
  }
  const list = opt.list ? `<datalist id="${id}-l">${opt.list.map(o => `<option value="${esc(o)}">`).join('')}</datalist>` : '';
  return `<label class="field"><span>${esc(label)}${lock}</span><input type="${type === 'number' ? 'number' : 'text'}" id="${id}" data-key="${key}" data-type="${type}" value="${esc(v ?? '').replace(/^—$/, '')}" ${opt.list ? `list="${id}-l"` : ''} ${locked ? 'disabled' : ''} spellcheck="false" autocomplete="off">${list}${help}</label>`;
}
function renderParams() {
  const box = $('#cfgForm'), ban = $('#cfgBanner');
  const cfg = S.cfg;
  if (!base()) { ban.innerHTML = banner('warn', 'box', 'No workspace selected', 'Install or open a workspace in step 1 first.'); box.innerHTML = ''; return; }
  if (!cfg) { box.innerHTML = '<div class="empty"><b>Loading parameters…</b></div>'; return; }
  if (cfg.error) { ban.innerHTML = banner('bad', 'alert', 'Could not load parameters', esc(cfg.error)); box.innerHTML = ''; return; }
  const notes = [];
  if (!cfg.exists) notes.push(banner('warn', 'info', 'Template defaults shown', 'This workspace has no config.yaml yet. Review the values and select <b>Save parameters</b> to create it.'));
  if (cfg.portal?.error) notes.push(banner('bad', 'alert', 'Infoblox portal configuration invalid', esc(cfg.portal.error)));
  if (cfg.locked && !isAdmin()) notes.push(banner('', 'lock', 'Service location fixed', 'This workspace already has a deployment, so its service location stays as it is. The services and security policy can still change.'));
  else if (cfg.locked) notes.push(banner('warn', 'lock', 'Footprint parameters locked', `${esc(cfg.locked_reason)} Services and traffic settings stay editable.${cfg.location_open ? ' The service location can still be changed: this deployment has not created anything yet. Save, then resume it in step 3.' : ''}`));
  ban.innerHTML = notes.join('<div style="height:10px"></div>');
  const groupCard = g => `<div class="card"><div class="card-head"><div class="row"><div class="ex-ico">${ico(g.ico)}</div><div><h3>${g.title}</h3><div class="sub">${g.sub}</div></div></div></div><div class="form-grid">${g.fields.map(f => fieldHtml(f, cfg)).join('')}</div></div>`;
  // Groups whose every field is administrator-managed (AWS, VPN & BGP) are folded into one read-only
  // summary: they are shared by every SE's deployment, so there is nothing for the SE to set.
  const adminOnly = g => !cfg.admin_edit && g.fields.every(([k]) => cfg.fields?.[k]?.admin);
  const shared = CFG_GROUPS.filter(adminOnly);
  const sharedCard = shared.length ? sharedSummary(shared, cfg) : '';
  const cards = [];
  CFG_GROUPS.forEach(g => {
    if (!adminOnly(g)) cards.push(groupCard(g));
    else if (g === shared[0]) cards.push(sharedCard);
  });
  const foot = `<div class="actions row params-foot"><span class="sub" id="cfgFootNote"></span><button class="btn primary" id="cfgContinue">Save and continue to Provision →</button></div>`;
  if (!isAdmin()) {
    // SE view: only what the SE decides. AWS, VPN, BGP and traffic defaults are set by the administrator.
    const loc = CFG_GROUPS[0].fields.find(f => f[0] === 'infoblox.service_location');
    const svc = CFG_GROUPS.find(g => g.title === 'Services');
    const extra = CFG_GROUPS.find(g => g.title === 'DNS zones & DHCP ranges');
    box.innerHTML = groupCard({ title: 'Services', ico: 'shield', sub: 'Where NIOS-XaaS runs, what it serves and the Threat Defense security policy', fields: [loc, ...svc.fields] }) + groupCard(extra) + foot;
  } else box.innerHTML = cards.join('')
    + `<details class="adv"><summary>Advanced: demo traffic defaults, network &amp; timing</summary><div class="form-grid">${CFG_ADVANCED.map(f => fieldHtml(f, cfg)).join('')}</div></details>` + foot;
  $('#cfgContinue').onclick = continueToProvision;
  renderParamsFoot();
  $$('[data-key]', box).forEach(el => el.addEventListener('input', () => {
    S.cfgDirty = true; el.classList.remove('invalid');
    if (el.dataset.type === 'bool') el.parentElement.lastChild.textContent = el.checked ? 'Enabled' : 'Disabled';
    $('#cfgSave').textContent = 'Save parameters •';   // administrator view only
    renderParamsFoot();
  }));
  $('#cfgSave').textContent = 'Save parameters';
}
function sharedSummary(groups, cfg) {
  const fmt = ([k, label, type, opt]) => {
    const v = cfg.values?.[k];
    const opts = type === 'select' && Array.isArray(opt?.options) ? opt.options : null;
    const shown = opts ? (opts.find(o => String(o[0]) === String(v))?.[1] ?? v) : v;
    return `<div class="kv"><span>${esc(label)}</span><b id="sv-${k.replace(/\./g, '_')}">${esc(shown == null || shown === '' ? '—' : shown)}</b></div>`;
  };
  // The client instance type only matters when a dedicated client EC2 is launched.
  const relevant = ([k]) => k !== 'platform.client_instance_type' || cfg.values?.['platform.traffic_execution'] === 'dedicated_client';
  return `<div class="card shared-net"><div class="card-head"><div class="row"><div class="ex-ico">${ico('server')}</div><div><h3>Shared AWS connection <span class="lock" title="Managed by the controller administrator">${ico('lock', 13)}</span></h3>`
    + `<div class="sub">Managed by the controller administrator · read-only</div></div></div></div>`
    + `<div class="kv-row">${groups.flatMap(g => g.fields).filter(relevant).map(fmt).join('')}</div>`
    + `<small class="help">Every SE's deployment uses the same shared VPC, subnet and virtual private gateway in this region, and these BGP ASNs. Changing them would stop the tunnels or BGP from coming up. Your deployment's own service network, tunnel addresses, customer gateways and VPNs are chosen automatically when you deploy. ${cfg.values?.['platform.traffic_execution'] === 'dedicated_client' ? 'A dedicated client EC2 is launched per deployment.' : 'Demo traffic runs from this workspace on the controller; no EC2 instance is launched.'}</small></div>`;
}
function renderParamsFoot() {
  const btn = $('#cfgContinue'), note = $('#cfgFootNote');
  if (!btn) return;
  const pending = S.cfgDirty || !S.cfg?.exists;
  btn.textContent = `${pending ? 'Save and continue to Provision' : 'Continue to Provision'} →`;
  if (note) note.textContent = pending ? (S.cfg?.exists ? 'You have unsaved changes.' : 'Nothing saved yet: this creates the workspace config.yaml.') : 'Parameters saved.';
}
async function continueToProvision() {
  const btn = $('#cfgContinue');
  if (S.cfgDirty || !S.cfg?.exists) {
    const ok = await saveConfig(collectConfig(), btn);
    if (!ok) return;
  }
  go('provision');
}
function collectConfig() {
  const out = {};
  $$('#cfgForm [data-key]').forEach(el => {
    if (el.disabled) return;
    const k = el.dataset.key;
    if (el.dataset.type === 'bool') out[k] = el.checked;
    else if (el.dataset.type === 'number') out[k] = el.value === '' ? '' : Number(el.value);
    else out[k] = el.value.trim();
  });
  return out;
}
async function saveConfig(values, btn) {
  return busy(btn, 'Saving…', async () => {
    try {
      S.cfg = await wsApi('/config', { method: 'POST', body: { values } });
      S.cfgDirty = false; S.svcDraft = null; renderParams(); await refresh();
      toast(S.cfg?.applied?.detail ? esc(S.cfg.applied.detail) : isAdmin() ? 'Parameters saved to the workspace config.yaml' : 'Services saved', S.cfg?.applied?.state === 'failed' ? 'warn' : undefined);
      return true;
    } catch (e) {
      const parts = String(e.message).split('; ');
      toast(`Parameters not saved: ${esc(e.message)}`, 'bad');
      $('#cfgBanner').innerHTML = banner('bad', 'alert', 'Parameters not saved', `<ul style="margin:6px 0 0;padding-left:18px">${parts.map(p => `<li>${esc(p)}</li>`).join('')}</ul>`);
      parts.forEach(p => { const k = Object.keys(values).find(key => p.startsWith(key)); if (k) $(`[data-key="${k}"]`)?.classList.add('invalid'); });
      window.scrollTo({ top: 0, behavior: 'smooth' });
      return false;
    }
  });
}

/* ------------------------------------------------------------------ 4 provision */
function provDecision(x) {
  const goto = (step, label, cls = '') => `<button class="btn sm ${cls}" data-goto="${step}">${label}</button>`;
  if (!base()) return banner('warn', 'box', 'Install a workspace first', 'Provisioning runs inside an isolated workspace container.', goto('install', 'Go to step 1', 'primary'));
  if (!x.connected) return banner('bad', 'alert', 'Workspace unreachable', esc(S.stateErr || 'Connecting…'));
  if (!x.authed) return banner('warn', 'key', 'API key required', 'Validate the Infoblox API key and API access first.', goto('access', 'Go to step 2', 'primary'));
  if (!x.r) return banner('warn', 'shield', 'API access not checked', 'Run validation so the backend can confirm deployment prerequisites.', goto('access', 'Validate now', 'primary'));
  if (x.d && !x.ready && x.resumeBlockers.length) {
    return banner('bad', 'alert', 'Resume blocked', `Deployment <b class="mono">${esc(x.d.deployment_id)}</b> is kept, but these prerequisites must pass before it can resume: <b>${esc(x.resumeBlockers.join(', '))}</b>.`, goto('access', 'Review access checks'));
  }
  if (!x.d && !x.depReady) {
    return banner('bad', 'alert', 'Deployment blocked', `These prerequisites did not pass: <b>${esc(failedChecks(x.r).join(', '))}</b>.`, goto('access', 'Review access checks'));
  }
  if (x.rec === 'partial') return banner('bad', 'alert', 'Review required', 'Only part of the saved deployment could be verified. No deployment changes are allowed until the ownership/state issue is resolved.');
  if (x.running) return banner('run', 'sync', `Running: ${esc(x.j.label)}`, 'Follow progress here and in the live console. Closing the browser does not stop the job.', '<button class="btn sm" id="dStop">Interrupt</button>');
  if (!x.cfgExists) return banner('warn', 'list', 'Save deployment parameters', 'This workspace has no config.yaml yet.', goto('access', 'Go to step 2', 'primary'));
  if (!x.d && x.s.local_record_detected && x.s.local_record_phase && !['cleaned', 'aws-cleaned'].includes(x.s.local_record_phase)) {
    // The engine treats this record as the active deployment and refuses "Deploy new", so do not offer it.
    const rd = x.s.reconciliation?.detail;
    return banner('warn', 'alert', 'Saved deployment not verified',
      `This workspace has an active deployment record (stopped at “${esc(phaseTitle(x.s.local_record_phase))}”), but the live check could not confirm it${rd ? `:<br><small class="mono">${esc(rd)}</small>` : '.'}<br>A new deployment is refused while it exists. Re-run the access check; if this persists, update the workspace to the current code (Resume appears once it is verified).`,
      goto('access', 'Re-run access check', 'primary'));
  }
  if (!x.d) {
    const stale = x.rec === 'stale' ? ' A stale local record was found and will be ignored.' : '';
    const cp = x.s.cleanup_pending ? `<br><small>Previous deployment <b class="mono">${esc(x.s.cleanup_pending.deployment_id)}</b> still has a NIOS-XaaS service to remove (see step 4); its service network stays reserved.</small>` : '';
    const plan = x.s.pending_plan;
    const planPortal = plan?.portal_url || '';
    // A legacy plan without realm metadata is refused by the backend (UNKNOWN REALM), like one from another realm.
    const planMismatch = plan && (!plan.portal_url || (x.s.portal?.url && planPortal !== x.s.portal.url));
    if (plan && planMismatch) return banner('bad', 'alert', `Saved plan ${esc(plan.deployment_id)} belongs to another realm`,
      `It was planned against <b>${plan.portal_url ? esc(portalText(planPortal)) : 'an unknown realm (legacy plan)'}</b>, but this workspace uses <b>${esc(portalText(x.s.portal.url))}</b>. The backend refuses to deploy it. Restore the original realm in step 2, or plan again.${cp}`,
      '<button class="btn" id="dPlan">Discard &amp; plan again</button>');
    if (plan) return banner('ok', 'list', `Saved plan ${esc(plan.deployment_id)}`,
      `Previewed ${esc(plan.created_at || '')} against <b>${esc(portalText(planPortal))}</b>: service network <b class="mono">${esc(plan.service_network?.cidr)}</b>, tunnels <b class="mono">${esc((plan.tunnel_inside_cidrs || []).join(', '))}</b>. Deploying executes exactly this plan.${stale}${cp}`,
      '<button class="btn" id="dPlan">Discard &amp; plan again</button><button class="btn primary" id="dSaved">Deploy this plan</button>');
    return banner('ok', 'rocket', 'Ready to deploy', `All checks passed. Deploying creates this demo's NIOS-XaaS service and its VPN connection to AWS. It usually takes <b>15–25 minutes</b>; you can close the browser and come back, progress is saved.${stale}${cp}`,
      '<button class="btn" id="dPlan">Preview plan (dry run)</button><button class="btn primary" id="dNew">Deploy new NIOS-XaaS</button>');
  }
  if (x.ready) return banner('ok', 'check', `DEMO READY · ${esc(x.d.deployment_id)}`, `NIOS-XaaS is serving on <b class="mono">${esc(x.d.service_ip || x.d.service_network?.dns)}</b> with BGP up and routes learned.`,
    `${goto('traffic', 'Generate demo traffic', 'primary')}<button class="btn sm ghost" id="dResume">Re-run reconcile</button>`);
  if (x.unconfirmed) return unconfirmedBanner(x, '<button class="btn primary" id="dResume">Resume deployment</button>');
  if (x.attention) return banner('warn', 'alert', 'Connectivity attention required', `The deployment is not serving yet. State is preserved. Fix connectivity, then resume.${x.d.last_error ? `<br><small class="mono">${esc(x.d.last_error)}</small>` : ''}`, '<button class="btn primary" id="dResume">Resume deployment</button>');
  if (x.failed) return banner('bad', 'x', `Last deploy run failed at “${esc(phaseTitle(nextPhase(x.phase)))}”`, `Exit code ${esc(x.j.returncode)}. The checkpoint is kept, so resuming continues from the last completed stage. See the live console for the error.`, '<button class="btn primary" id="dResume">Resume deployment</button>');
  return banner('warn', 'sync', `Resumable at “${esc(phaseTitle(x.phase))}”`, `Deployment <b class="mono">${esc(x.d.deployment_id)}</b> is incomplete. Resume it rather than creating a new one.`, '<button class="btn primary" id="dResume">Resume deployment</button>');
}
const phaseTitle = k => PHASES.find(p => p.key === k)?.title || k;
const nextPhase = k => { const o = PHASES.map(p => p.key), i = o.indexOf(k); return o[Math.min(i + 1, o.length - 1)] || o[0]; };
// Ready in the checkpoint, but the last live check could not confirm it (partial resources, or tunnels/BGP down now).
function unconfirmedBanner(x, actions = '') {
  const rec = x.s.reconciliation || {}, live = x.s.live, down = (live?.tunnels || []).filter(t => !(t.status === 'UP' && t.routes > 0));
  const why = down.length ? `Live AWS check: ${down.map(t => `${esc(t.outside_ip)} ${esc(t.status)}, ${esc(t.routes)} routes`).join(' · ')}.`
    : rec.state === 'partial' ? `Only part of the deployment was found: ${esc(rec.detail || '')}` : 'Run the access check in step 2 to confirm it against AWS and Infoblox.';
  return banner('warn', 'alert', 'Recorded as ready, not confirmed live', `${why} Traffic stays disabled until it is confirmed.`, `<button class="btn sm" data-goto="access">Re-check</button>${actions}`);
}
function phaseStates(x) {
  const order = PHASES.map(p => p.key);
  let idx = x.phase ? order.indexOf(x.phase) : -1;
  if (x.attention || x.unconfirmed) idx = 4;
  return PHASES.map((p, i) => {
    if (i <= idx) return 'ok';
    if ((x.attention || x.unconfirmed) && i === 5) return x.deploying ? 'run' : 'warn';
    if (x.failed && !x.deploying && i === idx + 1) return 'bad';
    if (x.deploying && i === idx + 1) return 'run';
    return 'pending';
  });
}
function phaseDetail(key, d) {
  if (!d) return '';
  const tel = d.vpn_telemetry || [];
  return {
    planned: d.service_network ? `Service network ${d.service_network.cidr} · DNS ${d.service_network.dns} · tunnels ${(d.tunnel_inside_cidrs || []).join(', ')}` : '',
    'csp-ready': d.service_ip ? `Service IP ${d.service_ip} · PoP IPs ${(d.pop_ips || []).join(', ')}` : '',
    'aws-vpn-ready': d.vpn_connection_ids ? `VPNs ${(d.vpn_connection_ids || []).join(', ')} · VGW ${d.vgw_id}` : '',
    'client-ready': d.client_instance_id ? `Routes propagated · client ${d.client_instance_id}` : (['client-ready', 'csp-tunnels-updated', 'ready', 'bgp-attention'].includes(d.phase) ? 'Routes propagated · traffic runs from this runtime' : ''),
    'csp-tunnels-updated': d.aws_outside_ips ? `AWS outside IPs ${(d.aws_outside_ips || []).join(', ')}` : '',
    ready: tel.length ? tel.map((t, i) => `T${i + 1}: ${t.status || '?'} · ${t.routes ?? 0} routes`).join('  ·  ') : '',
  }[key] || '';
}
function renderProvision(x) {
  setHTML($('#provDecision'), provDecision(x) + (S.reverifying ? `<div style="height:10px"></div>${banner('run', 'sync', 'Re-verifying deployment', 'Checking the finished deployment against AWS and Infoblox…')}` : ''));
  const v = S.cfg?.values || {};
  const svc = [v['services.dns_enabled'] && 'DNS', v['services.dhcp_enabled'] && 'DHCP', v['services.threat_defense_enabled'] && 'Threat Defense'].filter(Boolean);
  setHTML($('#planFacts'), S.cfg?.values ? (!isAdmin() ? [
    fact('Infoblox portal', realmText(realmByKey(v['infoblox.realm']))), fact('Service location', v['infoblox.service_location']), fact('Services', svc.join(' · ') || 'none'),
    fact('Security policy', v['services.threat_defense_enabled'] ? (v['services.security_policy'] || 'tenant default') : 'Threat Defense off'),
  ] : [
    fact('Infoblox portal', realmText(realmByKey(v['infoblox.realm']))),
    fact('AWS region', v['platform.aws_region']), fact('Service location', v['infoblox.service_location']), fact('Endpoint size', v['infoblox.endpoint_size']),
    fact('Services', svc.join(' · ') || 'none'), fact('BGP ASNs', `${v['vpn.customer_gateway_asn']} ↔ ${v['vpn.aws_bgp_asn']}`), fact('Service pool', `${v['platform.service_network_pool.cidr']} → /${v['platform.service_network_pool.prefix']}`),
  ]).join('') : '<div class="empty">Parameters not loaded</div>');
  const states = phaseStates(x);
  const last = x.deploying ? [...(x.j.log_tail || [])].reverse().find(l => l.trim() && !l.startsWith('+')) : '';
  setHTML($('#provTimeline'), PHASES.map((p, i) => {
    const st = states[i], det = phaseDetail(p.key, x.d);
    return `<div class="phase ${st}">${si(st === 'pending' ? '' : st, i + 1)}<div><h4>${p.title}</h4><p>${p.desc}</p><div class="tech">${esc(p.tech)}</div>${det && st !== 'pending' ? `<div class="tech" style="color:var(--ib-green-700)">${esc(det)}</div>` : ''}${st === 'run' && last ? `<div class="now">${esc(last.slice(0, 220))}</div>` : ''}</div><span class="pill ${st === 'ok' ? 'ok' : st === 'run' ? 'run' : st === 'warn' ? 'warn' : ''}">${st === 'ok' ? 'Done' : st === 'run' ? 'Running' : st === 'warn' ? 'Attention' : 'Pending'}</span></div>`;
  }).join(''));
  const done = states.filter(s => s === 'ok').length + (states.includes('run') ? 0.5 : 0);
  const pct = Math.round(done / PHASES.length * 100);
  $('#provBar').style.width = `${pct}%`; $('#provPct').textContent = `${pct}%`;
  $('#provBarWrap').classList.toggle('run', x.deploying);
  const pill = $('#provPill');
  if (x.deploying) { pill.className = 'pill run'; pill.innerHTML = `<span class="dot"></span>${fmtDur(x.j.elapsed)}`; }
  else if (x.ready) { pill.className = 'pill ok'; pill.textContent = 'Demo ready'; }
  else if (x.unconfirmed) { pill.className = 'pill warn'; pill.textContent = 'Not confirmed live'; }
  else if (x.attention) { pill.className = 'pill warn'; pill.textContent = 'Attention'; }
  else if (x.failed) { pill.className = 'pill bad'; pill.textContent = 'Failed'; }
  else if (x.d) { pill.className = 'pill warn'; pill.textContent = 'Resumable'; }
  else { pill.className = 'pill'; pill.textContent = 'Idle'; }
  $('#provSub').textContent = x.d ? `Deployment ${x.d.deployment_id}` : x.deploying ? 'Allocating a new deployment…' : 'No deployment yet';
  const bind = (id, fn) => { const b = $(id); if (b) b.onclick = fn; };
  bind('#dPlan', () => deploy({ new: true, dry_run: true }, $('#dPlan')));
  bind('#dNew', () => deploy({ new: true }, $('#dNew')));
  bind('#dResume', () => deploy({ resume: true }, $('#dResume')));
  bind('#dSaved', () => deploy({}, $('#dSaved')));
  bind('#dStop', stopJob);
}
async function deploy(body, btn) {
  await busy(btn, 'Checking prerequisites…', async () => {
    try { await runAction('deploy', body); } catch (e) { reportError(e, 'Deploy: '); }
  });
}

/* ------------------------------------------------------------------ 5 status */
// Resume button for step 4 (the same action as step 3), plus a link to the progress view.
function resumeButtons(x) {
  const off = x.running ? 'disabled title="Another operation is running"' : x.resumeBlockers.length ? `disabled title="${esc('Blocked: ' + x.resumeBlockers.join(', '))}"` : '';
  return `<button class="btn sm primary" id="sResume" ${off}>Resume deployment</button><button class="btn sm" data-goto="provision">View progress</button>`;
}
function renderStatus(x) {
  const d = x.d, ban = $('#statusBanner');
  if (!base()) ban.innerHTML = banner('warn', 'box', 'No workspace selected', '', '<button class="btn sm" data-goto="install">Go to step 1</button>');
  else if (!d && x.s.cleanup_pending) {
    const cp = x.s.cleanup_pending;
    ban.innerHTML = x.s.cleanup_enabled
      ? banner('warn', 'alert', `Cleanup not finished: ${esc(cp.deployment_id)}`,
        `AWS resources were removed and verified. ${esc(cp.csp_cleanup_detail || 'The NIOS-XaaS service was not verified as removed')}. Delete it in the Infoblox Portal, then select <b>Verify &amp; finish cleanup</b>. The deployment record, PSKs and its service network are kept until then.`,
        `<button class="btn sm primary" id="finishCleanup">Verify &amp; finish cleanup</button>`)
      : banner('warn', 'alert', `Cleanup not finished: ${esc(cp.deployment_id)}`,
        `AWS resources were removed and verified by an earlier release. ${esc(cp.csp_cleanup_detail || 'The NIOS-XaaS service was not verified as removed')}. Cleanup is disabled in this release, so the administrator must finish it. The deployment record, PSKs and its service network are kept until then.`);
    const b = $('#finishCleanup');
    if (b) { gate(b, x.running, 'An operation is running'); b.onclick = () => busy(b, 'Checking…', () => runAction('cleanup', { confirm_deployment_id: cp.deployment_id }).catch(e => reportError(e, 'Cleanup: '))); }
  }
  else if (!d) ban.innerHTML = x.s.local_record_detected
    ? unverifiedBanner(x)
    : banner('', 'info', 'No active deployment', 'Provision NIOS-XaaS in step 3 to see live status here.', '<button class="btn sm" data-goto="provision">Go to step 3</button>');
  else if (x.s.expiry?.status === 'expired') ban.innerHTML = banner('warn', 'alert', 'Past its lifetime: cleanup due', `Deployment <b class="mono">${esc(d.deployment_id)}</b> expired ${esc(expiryText(x.s.expiry))}. Automatic cleanup is disabled in this release: ask the controller administrator for a reviewed cleanup. Its resources keep running and billing until then.`);
  else if (x.ready) ban.innerHTML = banner('ok', 'check', 'DEMO READY', `Deployment <b class="mono">${esc(d.deployment_id)}</b> · service IP <b class="mono">${esc(d.service_ip)}</b> · updated ${esc(d.last_updated_at || '—')}`);
  else if (x.unconfirmed) ban.innerHTML = unconfirmedBanner(x, '<button class="btn sm" data-goto="provision">Go to step 3</button>');
  else if (x.attention) ban.innerHTML = banner('warn', 'alert', 'Connectivity attention required', `${esc(d.last_error || 'BGP readiness timeout')}. State is preserved: once connectivity is fixed, resume. It reuses this deployment and creates nothing new.`, resumeButtons(x));
  else if (x.failed) ban.innerHTML = banner('bad', 'x', 'Last deploy run failed', `Exit code ${esc(x.j.returncode)} at “${esc(phaseTitle(nextPhase(x.phase)))}”. Resuming continues from the last completed stage.`, resumeButtons(x));
  else ban.innerHTML = banner(x.deploying ? 'run' : 'warn', 'sync', x.deploying ? 'Provisioning in progress' : 'Deployment incomplete', `Current stage: <b>${esc(phaseTitle(x.phase))}</b>`, '<button class="btn sm" data-goto="provision">View progress</button>');
  const sr = $('#sResume');
  if (sr) sr.onclick = () => { deploy({ resume: true }, sr); go('provision'); };

  // Prefer the live AWS observation from the last reconciliation; otherwise the checkpoint's saved telemetry.
  const states = phaseStates(x), liveTel = x.s.live?.tunnels || [], tel = liveTel.length ? liveTel : (d?.vpn_telemetry || []);
  const allUp = tel.length > 0 && tel.every(t => String(t.status).toUpperCase() === 'UP' && (t.routes || 0) > 0);
  const node = (icon, title, sub, ok) => `<div class="node ${ok ? 'ok' : ''}"><div class="n-ico">${ico(icon, 20)}</div><b>${title}</b><span>${esc(sub || 'pending')}</span></div>`;
  const link = (label, st) => `<div class="link ${st}"><span>${label}</span><div class="wire"></div></div>`;
  setHTML($('#topo'), (d?.client_instance_id ? node('laptop', 'Demo client', d.client_instance_id, states[3] === 'ok') : node('server', 'Controller runtime', 'traffic source', states[3] === 'ok'))
    + link('VPC route', states[3] === 'ok' ? 'ok' : '')
    + node('router', 'AWS VPN gateway', isAdmin() ? d?.vgw_id : (states[2] === 'ok' ? 'shared' : ''), states[2] === 'ok')
    + link('IPsec · BGP', allUp ? 'ok' : x.attention ? 'warn' : '')
    + node('cloud', 'NIOS-XaaS', d?.service_ip || d?.service_network?.dns, states[1] === 'ok'));

  setHTML($('#tunnels'), tel.length ? tel.map((t, i) => {
    const up = String(t.status).toUpperCase() === 'UP' && (t.routes || 0) > 0;
    // SE view: is the connection up. VPN IDs, outside IPs and AWS messages are administrator detail.
    const dl = isAdmin() ? `<dt>VPN</dt><dd>${esc(t.vpn)}</dd><dt>Outside IP</dt><dd>${esc(t.outside_ip)}</dd><dt>Routes learned</dt><dd>${esc(t.routes ?? 0)}</dd><dt>Status message</dt><dd>${esc(t.message || '—')}</dd>` : `<dt>Routes learned</dt><dd>${esc(t.routes ?? 0)}</dd>`;
    return `<div class="tunnel ${up ? 'up' : 'down'}"><div class="tunnel-head"><b>Tunnel ${i + 1}</b><span class="pill ${up ? 'ok' : 'warn'}">${up ? 'BGP up' : esc(t.status || 'down')}</span></div><dl>${dl}</dl></div>`;
  }).join('') : (d?.vpn_connection_ids || []).length
    ? d.vpn_connection_ids.map((v, i) => `<div class="tunnel"><div class="tunnel-head"><b>Tunnel ${i + 1}</b><span class="pill">Awaiting telemetry</span></div>${isAdmin() ? `<dl><dt>VPN</dt><dd>${esc(v)}</dd><dt>Inside CIDR</dt><dd>${esc((d.tunnel_inside_cidrs || [])[i])}</dd></dl>` : ''}</div>`).join('')
    : '<div class="empty" style="grid-column:1/-1"><b>No tunnels yet</b>Tunnels appear after the AWS VPN stage.</div>');

  $('#statusFactsTitle').textContent = isAdmin() ? 'Resources' : 'Summary';
  // SE view: what the SE needs during a demo. Every AWS and VPN resource ID is administrator detail.
  if (!isAdmin()) setHTML($('#statusFacts'), d ? [
    ['Deployment', d.deployment_id], ['NIOS-XaaS service IP', d.service_ip || d.service_network?.dns], ['Service location', d.service_location || S.cfg?.values?.['infoblox.service_location']],
    ['Infoblox portal', d.portal_url ? portalText(d.portal_url) : '—'], ['Expires', expiryText(x.s.expiry)], ['Last checked', statusSource(x)],
  ].map(([k, v]) => fact(k, v)).join('') : '<div class="empty" style="grid-column:1/-1">No deployment yet.</div>');
  else setHTML($('#statusFacts'), d ? [
    ['Deployment ID', d.deployment_id], ['Phase', d.phase], ['Infoblox portal', d.portal_url ? portalText(d.portal_url) : `Unknown realm (legacy record): run demo migrate-realm --deployment-id ${d.deployment_id}`],
    ['Region', d.region], ['VPC', d.vpc_id], ['Subnet', d.subnet_id], ['Route tables', d.route_table_ids],
    ['Service network', d.service_network?.cidr], ['Service IP', d.service_ip || d.service_network?.dns], ['PoP IPs', d.pop_ips], ['VGW', d.vgw_id],
    ['Customer gateways', d.customer_gateway_ids], ['VPN connections', d.vpn_connection_ids], ['AWS outside IPs', d.aws_outside_ips], ['Tunnel inside CIDRs', d.tunnel_inside_cidrs],
    ['Traffic runs from', d.client_instance_id ? `Dedicated client ${d.client_instance_id}` : 'This runtime on the controller (no client EC2)'], ['Last updated', d.last_updated_at], ['Reconciliation', x.s.reconciliation?.state],
    ['Status source', statusSource(x)],
    ['Expires', expiryText(x.s.expiry)],
    // Checks the engine ran before READY: saved in the checkpoint, not re-run by the live check.
    ...Object.entries(d.service_checks || {}).map(([k, c]) => [`Saved check · ${k}`, `${c.ok ? '✓' : '✗'} ${c.detail || ''}${c.observed_at ? ` (${c.observed_at})` : ''}`]),
  ].map(([k, v]) => fact(k, v)).join('') : '<div class="empty" style="grid-column:1/-1">No resources recorded.</div>');
  // Lifetime: shown to everyone; one extension per deployment (platform.extension_days, default 20).
  const e = x.s.expiry, until = t => t ? t.replace('T', ' ').replace('Z', ' UTC') : '';
  setHTML($('#expiryBox'), !d || !e?.expires_at ? '' : e.extendable
    ? banner('', 'clock', `Lifetime: until ${esc(until(e.expires_at))}`, `Need it longer for this POC? You can extend it once by ${esc(e.extension_days)} days.`, `<button class="btn sm" id="extendBtn">Extend by ${esc(e.extension_days)} days</button>`)
    : e.extended_at ? banner('', 'clock', `Lifetime: until ${esc(until(e.expires_at))}`, `Extended on ${esc(until(e.extended_at))}. A deployment can be extended once; ask the administrator if you need more time.`) : '');
  const eb = $('#extendBtn');
  if (eb) { gate(eb, x.running, 'An operation is running'); eb.onclick = () => busy(eb, 'Extending…', async () => { try { const r = await wsApi('/expiry/extend', { method: 'POST', body: {} }); toast(`Extended: the deployment now runs until ${esc(until(r.expiry?.expires_at))}`); await refresh(); } catch (err) { reportError(err); } }); }
  const cleanupOn = !!x.s.cleanup_enabled;
  setHTML($('#cleanupText'), cleanupOn
    ? 'Deletes and verifies this deployment\'s AWS VPN connections, customer gateways, demo client (if any) and security groups; the shared VPC/VGW stays. The NIOS-XaaS service in the Infoblox Portal is <b>not</b> deleted automatically, and cleanup finishes once it is verified gone. A cleaned deployment cannot be resumed.'
    : '<b>Disabled in this release.</b> Automatic cleanup stays off until the CSP deletion contract and AWS ownership checks have been validated. Nothing is deleted from this page. This deployment\'s VPNs, customer gateways, demo client (if any) and NIOS-XaaS service keep running, and billing, until the controller administrator removes them in a reviewed cleanup. The deployment record and PSKs are preserved for that.');
  $('#cleanupBtn').textContent = cleanupOn ? 'Clean up…' : 'Cleanup disabled';
  gate($('#cleanupBtn'), !cleanupOn || !d || x.running, !cleanupOn ? 'Cleanup is disabled in this release' : !d ? 'No active deployment' : 'An operation is running');
  gate($('#statusCheckBtn'), !base() || !x.authed || x.running, 'Requires a validated workspace and no running job');
  gate($('#statusRefresh'), !base());
}
function expiryText(e) {
  if (!e?.expires_at) return 'Not recorded (older deployment)';
  const h = e.hours_left, when = `${e.expires_at.replace('T', ' ').replace('Z', ' UTC')}`;
  const left = h <= 0 ? 'expired: cleanup due' : h < 48 ? `${Math.round(h)} h left` : `${Math.round(h / 24)} days left`;
  return `${when} · ${left}${e.host_report && isAdmin() ? ` · host scan: ${e.host_report.status}` : ''}${e.extended_at ? ' · extended' : ''}`;
}
function statusSource(x) {
  const s = x.s, mins = s.verified_at ? Math.max(0, Math.round((Date.now() / 1000 - s.verified_at) / 60)) : null;
  if (s.status_source === 'job') return x.phase === 'ready' ? 'This session\'s deploy run (BGP, routes and DNS checked by the engine)' : 'Checkpoint written by this session\'s deploy run';
  if (s.status_source === 'live') return `Live AWS and Infoblox check, ${mins === 0 ? 'just now' : `${mins} min ago`}${mins > 15 ? ' · re-check for current state' : ''}`;
  return 'Saved checkpoint only (not a live observation)';
}
async function cleanup() {
  const x0 = derive(), d = x0.d; if (!d || !x0.s.cleanup_enabled) return;
  const ok = await modal({ title: 'Clean up this deployment?', tone: 'danger', ok: 'Clean up', icon: 'trash', confirmText: d.deployment_id,
    body: `<p><b>Deleted (AWS):</b> this deployment's VPN connections, customer gateways, demo client (if any) and security groups. Each is checked for this deployment's tag before deletion and verified gone afterwards. The shared VPC/VGW stays.</p>
      <p><b>Not deleted:</b> the NIOS-XaaS universal service, endpoint and access location in the Infoblox Portal, and any demo DNS zone or DHCP network created in step 5. Remove those in the Infoblox Portal; this page then verifies the endpoint is gone and finishes the cleanup.</p>
      <p>If any AWS deletion fails, nothing is marked cleaned and the PSKs are kept so you can retry. A cleaned deployment cannot be resumed.</p>` });
  if (!ok) return;
  try { await runAction('cleanup', { confirm_deployment_id: d.deployment_id }); } catch (e) { reportError(e, 'Cleanup: '); }
}

/* ------------------------------------------------------------------ 6 discovery */
async function loadInsights() {
  if (!base() || !derive().authed) { S.insights = null; return; }
  S.insightsTried = true;
  try { const r = await wsApi('/insights'); S.insights = r.locked ? null : r; } catch { /* keep the last view */ }
  if (S.notifyInventory && S.insights) {
    S.notifyInventory = false;
    const d = S.insights.discovery, t = S.insights.tide;
    toast(d ? `Devices: <b>${num(d.assets)}</b> discovered, <b>${num(d.with_ip)}</b> eligible for DNS and Threat Defense${t ? ` · <b>${num(t.count)}</b> threat domains` : ''}` : 'No devices found: DNS and Threat Defense will be skipped; synthetic DHCP still runs.', d ? '' : 'warn');
  }
  const ds = $('#devSummary');
  if (ds && S.insights?.discovery) ds.textContent = `${num(S.insights.discovery.assets)} devices, ${num(S.insights.discovery.with_ip)} eligible${S.insights.tide ? ` · ${num(S.insights.tide.count)} threat domains` : ''}`;
}
const when = iso => { if (!iso) return '—'; const t = new Date(iso); return isNaN(t) ? String(iso) : t.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }); };
function bars(rows) {
  if (!rows?.length) return '<div class="empty">Nothing yet</div>';
  const max = Math.max(...rows.map(r => r[1]), 1);
  return rows.map(([k, n]) => `<div class="bar"><b title="${esc(k)}">${esc(k)}</b><span>${num(n)}</span><i><em style="width:${Math.max(2, n / max * 100)}%"></em></i></div>`).join('');
}
function renderDiscovery(x) {
  const ins = S.insights, d = ins?.discovery, t = ins?.tide, ban = $('#discBanner');
  const why = !x.ready ? 'Requires a DEMO READY deployment' : x.running ? 'Another operation is running' : '';
  ['discoverBtn', 'tideBtn', 'prepareBtn'].forEach(id => gate($('#' + id), !!why, why));
  if (!base()) ban.innerHTML = banner('warn', 'box', 'No workspace selected', '', '<button class="btn sm" data-goto="install">Go to step 1</button>');
  else if (!x.authed) ban.innerHTML = banner('warn', 'key', 'API key required', 'The inventory is shown once the API key is validated for this session.', '<button class="btn sm" data-goto="access">Go to step 2</button>');
  else if (!x.d && x.s.local_record_detected) ban.innerHTML = unverifiedBanner(x);
  else if (!x.ready) ban.innerHTML = banner('warn', 'rocket', 'Discovery runs against a DEMO READY deployment', 'It uses the deployment\'s portal and traffic settings. Finish provisioning first.', '<button class="btn sm" data-goto="provision">Go to step 3</button>');
  else if (d?.error) ban.innerHTML = banner('bad', 'alert', 'Device inventory unreadable', esc(d.error));
  else if (!d) ban.innerHTML = banner('', 'db', 'No devices discovered yet', 'Select <b>Refresh devices</b> to pull the tenant\'s Asset Insights inventory, or <b>Prepare both</b> to also snapshot TIDE threat domains.');
  else ban.innerHTML = banner('ok', 'users', `${num(d.assets)} devices from Asset Insights`, `Inventory updated ${esc(when(d.updated_at))}. ${num(d.with_ip)} have a usable IP, so DNS and Threat Defense queries can be sent on their behalf.${d.synthetic ? ` ${num(d.synthetic)} synthetic DHCP clients are kept separate.` : ''}`);
  const stat = (k, v, tone = '') => `<div class="stat ${tone}"><div class="k">${k}</div><div class="v">${v}</div></div>`;
  setHTML($('#discStats'), stat('Devices', d ? num(d.assets) : '—', d?.assets ? 'ok' : '') + stat('With a usable IP', d ? num(d.with_ip) : '—')
    + stat('Distinct IPs', d ? num(d.distinct_ips) : '—') + stat('With a MAC', d ? num(d.with_mac) : '—'));
  setHTML($('#discSources'), bars(d?.by_source)); setHTML($('#discTypes'), bars(d?.by_type));
  const f = S.devFilter.toLowerCase();
  const devs = (d?.devices || []).filter(r => !f || [r.hostname, r.asset_id, r.ip, r.mac, r.type, r.vendor, r.os, r.source].some(v => String(v || '').toLowerCase().includes(f)));
  const shown = devs.slice(0, 100);
  setHTML($('#devTable'), d?.devices?.length
    ? `<thead><tr><th>Device</th><th>IP</th><th class="hide-sm">MAC</th><th>Type</th><th class="hide-sm">Vendor / OS</th><th class="hide-sm">Seen by</th><th>DNS</th></tr></thead><tbody>${shown.map(r => `<tr><td><b>${esc(r.hostname || r.asset_id)}</b></td><td class="num mono">${esc(r.ip || '—')}${r.ips > 1 ? ` <small class="faint">+${r.ips - 1}</small>` : ''}</td><td class="num mono hide-sm">${esc(r.mac || '—')}</td><td>${esc(r.type || '—')}</td><td class="hide-sm">${esc([r.vendor, r.os].filter(Boolean).join(' · ') || '—')}</td><td class="hide-sm">${esc(r.source || '—')}</td><td class="${r.dns ? 'ok' : 'bad'}">${r.dns ? 'yes' : 'no IP'}</td></tr>`).join('')}</tbody>`
      + `<tfoot><tr><td colspan="7" class="tbl-foot">Showing ${num(shown.length)} of ${num(devs.length)}${f ? ' matching' : ''} device(s)${d.truncated ? `; the table lists the first ${num(d.devices.length)} of ${num(d.assets)}` : ''}.</td></tr></tfoot>`
    : '<tbody><tr><td class="tbl-foot">No devices yet.</td></tr></tbody>');
  const pill = $('#tidePill');
  pill.className = `pill ${t?.count ? 'ok' : ''}`; pill.textContent = t ? `${num(t.count)} domains` : 'Not fetched';
  $('#tideSub').textContent = t ? `Snapshot taken ${when(t.fetched_at)}; used by Threat Defense scenarios` : 'Snapshot used by Threat Defense scenarios';
  setHTML($('#tideCats'), bars(t?.by_category));
  setHTML($('#tideSample'), t?.sample?.length ? t.sample.map(s => `<li>${esc(s.name)}<small>${esc(s.category || '')}</small></li>`).join('') : '<li class="faint">Fetch TIDE domains to see the snapshot.</li>');
}
/* Run results (shared by the traffic tabs). Spoof mode is send-only: no answers are observed locally. */
function runCards(kind) {
  const runs = (S.insights?.runs || []).filter(r => r.kind === kind).slice(0, 6);
  if (!runs.length) return `<div class="empty" style="grid-column:1/-1"><b>No runs yet</b>Results appear here after each run, as well as in the Infoblox Portal.</div>`;
  return runs.map(r => {
    const sendOnly = r.source_mode === 'spoof';
    const rc = Object.entries(r.rcodes || {}).sort((a, b) => b[1] - a[1]).slice(0, 5)
      .map(([k, n]) => `<span class="rc ${/NXDOMAIN|REFUSED|SERVFAIL/.test(k) ? 'bad' : ''}">${esc(k)} ${num(n)}</span>`).join('');
    const err = (r.errors || []).map(([k, n]) => `${esc(k)} (${num(n)})`).join('; ');
    return `<div class="run"><div class="run-head"><b>${esc(r.label)}</b><time>${esc(when(r.started))}</time></div>
      <div class="run-figs"><div><b>${num(r.total || 0)}</b><span>${sendOnly ? 'sent' : 'queries'}</span></div>${sendOnly ? '' : `<div><b>${num(r.answered || 0)}</b><span>answered</span></div>`}<div><b>${num(r.failed || 0)}</b><span>failed</span></div><div><b>${num(r.devices || 0)}</b><span>devices</span></div><div><b>${num(r.achieved_qps || 0)}</b><span>q/s</span></div></div>
      <div class="chips"><span class="rc">${esc(modeLabel(r.source_mode))}</span>${r.dry_run ? '<span class="rc">dry run</span>' : ''}${sendOnly ? '' : rc}</div>
      ${sendOnly && !r.dry_run ? '<p>Send-only: check Security Activity / DNS reports in the portal for the outcome.</p>' : ''}${err ? `<p>Errors: ${err}</p>` : ''}</div>`;
  }).join('');
}

/* ------------------------------------------------------------------ 7 services */
const SVC = [
  { id: 'dns', key: 'services.dns_enabled', ico: 'globe', title: 'DNS', desc: 'Resolution and authoritative answers on the NIOS-XaaS service IP.' },
  { id: 'dhcp', key: 'services.dhcp_enabled', ico: 'plug', title: 'DHCP', desc: 'Leases for the demo scope, relayed through the VPN.' },
  { id: 'td', key: 'services.threat_defense_enabled', ico: 'shield', title: 'Threat Defense', desc: 'DNS firewall that blocks and logs malicious domains.' },
];
function renderServices(x) {
  const v = S.cfg?.values || {};
  if (!S.svcDraft && S.cfg?.values) S.svcDraft = Object.fromEntries(SVC.map(s => [s.key, !!v[s.key]]).concat([['services.security_policy', v['services.security_policy'] || '']]));
  const draft = S.svcDraft || {};
  const ban = $('#svcBanner');
  const changed = SVC.some(s => draft[s.key] !== !!v[s.key]) || (draft['services.security_policy'] ?? '') !== (v['services.security_policy'] || '');
  if (!base()) ban.innerHTML = banner('warn', 'box', 'No workspace selected', '', '<button class="btn sm" data-goto="install">Go to step 1</button>');
  else if (!x.ready) ban.innerHTML = banner('warn', 'info', 'Nothing to switch on here: the deploy enables the services', 'DNS, DHCP and Threat Defense are turned on during provisioning, from your step 2 choices. Once the deployment is DEMO READY, devices and threat domains are collected automatically, and <b>Full demo</b> creates the demo zone and DHCP network for you. The buttons below are optional.', '<button class="btn sm" data-goto="provision">Go to step 3</button>');
  else if (changed) ban.innerHTML = banner('warn', 'sync', 'Unapplied service changes', 'Select <b>Apply service changes</b>. The parameters are saved, then the deployment is reconciled so NIOS-XaaS picks up the new capabilities.');
  else ban.innerHTML = banner('ok', 'check', 'Services are on: nothing to click here', `NIOS-XaaS <b class="mono">${esc(x.d?.service_ip)}</b> is delivering the enabled capabilities below. The buttons are optional: <b>Full demo</b> in step 8 creates the demo zone and DHCP network itself.`);

  const d = x.d, data = x.s.data || {};
  const svcActs = {
    dns: [['zones', { operation: 'apply' }, 'Create demo zone', 'primary'], ['zones', { operation: 'verify' }, 'Verify answers'], ['zones', { operation: 'test', limit: 5 }, 'Query it as devices'], ['zones', { operation: 'status' }, 'Zone status']],
    dhcp: [['ipam', { operation: 'apply' }, 'Create DHCP network', 'primary'], ['ipam', { operation: 'status' }, 'IPAM status'], ['ipam', { operation: 'leases' }, 'Read leases']],
    td: [['tide', {}, 'Fetch TIDE domains', 'primary']],
  };
  const kv = {
    dns: [['Service IP', d?.service_ip || '—'], ['Demo zone', `${shortId()}.acmesystems.com.`], ['Answers', 'authoritative (AA flag)']],
    dhcp: [['Scope', v['telemetry_integration.dhcp.subnet'] ? `${v['telemetry_integration.dhcp.subnet']}/${v['telemetry_integration.dhcp.cidr']}` : '—'], ['Range', `${v['telemetry_integration.dhcp.range_start'] || '—'} – ${v['telemetry_integration.dhcp.range_end'] || '—'}`], ['IP space', d?.deployment_id || 'demo-<date>-<time>-<id>']],
    td: [['TIDE domains', data.tide_domains ?? 'not fetched'], ['Fetched', data.tide_fetched_at || '—']],
  };
  const lockToggles = x.running || !S.cfg?.values;
  setHTML($('#svcCards'), SVC.map(s => {
    const on = !!draft[s.key], saved = !!v[s.key];
    const status = on !== saved ? ['warn', 'Pending apply'] : on ? (x.ready ? ['ok', 'Enabled'] : ['', 'Enabled at deploy']) : ['', 'Disabled'];
    const pol = s.id === 'td' ? `<label class="field"><span>Security policy</span><input type="text" id="svcPolicy" value="${esc(draft['services.security_policy'] || '')}" ${lockToggles ? 'disabled' : ''}></label>` : '';
    const acts = svcActs[s.id].map(([a, b, label, cls], i) => `<button class="btn sm ${cls || ''}" id="sa-${s.id}-${i}" data-act="${a}" data-body='${JSON.stringify(b)}' data-label="${esc(label)}">${label}</button>`).join('');
    return `<div class="svc"><div class="svc-top"><div class="svc-ico">${ico(s.ico, 22)}</div><div class="spacer"><h3>${s.title}</h3><p>${s.desc}</p></div><label class="switch" title="Enable ${s.title}"><input type="checkbox" data-svc="${s.key}" ${on ? 'checked' : ''} ${lockToggles ? 'disabled' : ''}><span class="track"></span></label></div>
      <div class="svc-body"><div><span class="pill ${status[0]}">${status[1]}</span></div>${kv[s.id].map(([k, val]) => `<div class="kv"><span>${k}</span><b>${esc(val)}</b></div>`).join('')}${pol}</div>
      <div class="svc-actions">${acts}</div></div>`;
  }).join(''));
  $$('[data-svc]').forEach(el => el.onchange = () => { S.svcDraft[el.dataset.svc] = el.checked; renderServices(derive()); });
  const pol = $('#svcPolicy'); if (pol) pol.onchange = () => { S.svcDraft['services.security_policy'] = pol.value.trim(); renderServices(derive()); };
  const why = !x.ready ? 'Requires a DEMO READY deployment' : x.running ? 'Another operation is running' : '';
  $$('[data-act]', $('#svcCards')).forEach(b => {
    const enabled = SVC.find(s => b.id.startsWith(`sa-${s.id}`));
    gate(b, !!why || !draft[enabled.key], why || `${enabled.title} is disabled`);
    b.onclick = () => serviceAction(b);
  });
  gate($('#svcApply'), !changed || lockToggles, !changed ? 'No changes to apply' : 'Wait for the running operation');
  // Same local files step 5 shows; state.data is withheld until the deployment is verified.
  const ins = S.insights || {};
  $('#dataAssets').textContent = data.assets ?? ins.discovery?.assets ?? '—';
  $('#dataTide').textContent = data.tide_domains ?? ins.tide?.count ?? '—';
}
async function serviceAction(btn) {
  await busy(btn, 'Starting…', async () => {
    try { await runAction(btn.dataset.act, JSON.parse(btn.dataset.body || '{}')); } catch (e) { reportError(e, `${btn.dataset.label}: `); }
  });
}
async function applyServices() {
  const x = derive(), btn = $('#svcApply');
  const saved = await saveConfig({ ...S.svcDraft }, btn);
  if (!saved || !x.d) return;
  const ok = await modal({ title: 'Apply services to NIOS-XaaS?', icon: 'sync', ok: 'Reconcile now',
    body: `<p>The new service selection is saved. To push it to the running universal service, the deployment is resumed. Existing gateways, VPNs and tunnels are reused, and the capabilities are updated.</p><p class="small">BGP readiness is re-checked at the end.</p>` });
  if (ok) deploy({}, btn);
}

/* ------------------------------------------------------------------ 8 traffic */
function bindRange(id) { const el = $('#' + id), o = $('#' + id + 'O'); const f = () => { o.textContent = el.value; renderEstimates(); }; el.addEventListener('input', f); f(); }
function seg(id, onPick) { $$(`#${id} button`).forEach(b => b.onclick = () => { $$(`#${id} button`).forEach(x => x.classList.toggle('on', x === b)); onPick(b.dataset.v); }); }
function renderEstimates() {
  const est = (limit, rate, dur, mult = 1, ratio = null) => {
    const qps = limit * rate * mult, total = qps * dur, over = qps > MAX_QPS;
    return `<div><span>Devices</span><b>${num(limit)}</b></div><div><span>Rate</span><b class="${over ? 'over' : ''}">${num(qps)} q/s</b></div><div><span>Duration</span><b>${fmtDur(dur)}</b></div><div><span>${ratio == null ? 'Total queries' : 'Threat queries'}</span><b>≈ ${num(ratio == null ? total : total * ratio)}</b></div>${over ? `<div style="flex-basis:100%;font-size:12px;color:#F2B33D">Above the ${MAX_QPS} q/s safety cap. The backend will refuse or throttle this run; lower devices or rate.</div>` : ''}`;
  };
  $('#dnsEst').innerHTML = est(+$('#dnsLimit').value, +$('#dnsRate').value, +$('#dnsDur').value);
  const sc = SCENARIOS.find(s => s.id === S.td.scenario) || SCENARIOS[0];
  $('#tdEst').innerHTML = est(+$('#tdLimit').value, +$('#tdRate').value, +$('#tdDur').value, sc.mult, sc.ratio);
}
// Defaults the SE can always return to, whatever they changed (devices, duration, rate, query types…).
const TRAFFIC_DEFAULTS = {
  dns: { dnsLimit: 10, dnsDur: 30, dnsRate: 1, profile: 'normal', types: ['A', 'AAAA'] },
  td: { tdLimit: 5, tdDur: 30, tdRate: 1, scenario: 'mixed-workload' },
  dhcp: { dhcpCount: 5, op: 'request' },
  full: {},
};
const EVERY = [[0, 'Run once'], [60, 'Every hour'], [480, 'Every 8 hours'], [720, 'Every 12 hours'], [1440, 'Every 24 hours']];
const FOR_HOURS = [[24, '1 day'], [72, '3 days'], [168, '7 days'], [0, 'Until the deployment expires']];
const everyText = m => m === 60 ? 'hour' : `${m / 60} hours`;
const hoursText = h => (FOR_HOURS.find(f => f[0] === h) || [0, `${h} hours`])[1].toLowerCase();
const RUN_LABEL = { dns: ['play', 'Send DNS queries'], td: ['shield', 'Run Threat Defense scenario'], dhcp: ['plug', 'Send DHCP traffic'], full: ['play', 'Generate demo traffic'] };
function runLabel(kind) {
  const every = +($(`#${kind}Every`)?.value || 0), [icon, text] = RUN_LABEL[kind];
  $(`#${kind}Run`).innerHTML = `${ico(every ? 'clock' : icon, 16)}${every ? `Start: ${esc(text.toLowerCase())} ${esc(EVERY.find(e => e[0] === every)[1].toLowerCase())}` : esc(text)}`;
  $(`#${kind}Hours`).disabled = !every;
}
function resetDefaults(kind) {
  const d = TRAFFIC_DEFAULTS[kind];
  for (const [id, v] of Object.entries(d)) { const el = $('#' + id); if (el && el.type === 'range') { el.value = v; el.dispatchEvent(new Event('input')); } }
  if (kind === 'dns') {
    S.dns.profile = d.profile; S.dns.types = new Set(d.types); S.dns.mode = null; $('#dnsDomains').value = ''; $('#dnsDry').checked = false;
    $$('#dnsTypes .chipsel').forEach(b => b.classList.toggle('on', S.dns.types.has(b.dataset.q)));
  }
  if (kind === 'td') { S.td.scenario = d.scenario; S.td.mode = null; $('#tdDry').checked = false; $$('#tdScen button').forEach(b => b.classList.toggle('on', b.dataset.s === d.scenario)); }
  if (kind === 'dhcp') { S.dhcp.op = d.op; $('#dhcpDry').checked = false; $$('#dhcpOp button').forEach(b => b.classList.toggle('on', b.dataset.v === d.op)); }
  if (kind === 'full') { $('#fullDry').checked = false; $('#fullSkipDhcp').checked = false; }
  $(`#${kind}Every`).value = '0'; runLabel(kind); renderEstimates(); renderTraffic(derive());
  toast('Default settings restored');
}
function buildRepeat() {
  $$('.repeat').forEach(box => {
    const k = box.dataset.for;
    box.innerHTML = `<label class="field"><span>Repeat</span><select id="${k}Every">${EVERY.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>`
      + `<label class="field"><span>For</span><select id="${k}Hours" disabled>${FOR_HOURS.map(([v, l]) => `<option value="${v}" ${v === 0 ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`
      + `<span class="spacer"></span><button class="btn sm ghost" type="button" data-defaults="${k}">Reset to defaults</button>`;
    $(`#${k}Every`).onchange = () => { runLabel(k); renderTraffic(derive()); };
    box.querySelector('[data-defaults]').onclick = () => resetDefaults(k);
  });
}
function buildTraffic() {
  buildRepeat();
  $('#dnsTypes').innerHTML = QTYPES.map(q => `<button class="chipsel ${S.dns.types.has(q) ? 'on' : ''}" data-q="${q}">${q}</button>`).join('');
  $$('#dnsTypes .chipsel').forEach(b => b.onclick = () => { const q = b.dataset.q; if (S.dns.types.has(q)) { if (S.dns.types.size > 1) S.dns.types.delete(q); } else S.dns.types.add(q); b.classList.toggle('on', S.dns.types.has(q)); });
  $('#tdScen').innerHTML = SCENARIOS.map(s => `<button data-s="${s.id}" class="${s.id === S.td.scenario ? 'on' : ''}"><b>${s.id}</b><p>${s.desc}</p><div class="meter"><span style="width:${Math.max(3, s.ratio * 100)}%"></span></div><div class="mrow"><span>threat ${Math.round(s.ratio * 100)}%</span><span>rate ×${s.mult}</span></div></button>`).join('');
  $$('#tdScen button').forEach(b => b.onclick = () => { S.td.scenario = b.dataset.s; $$('#tdScen button').forEach(x => x.classList.toggle('on', x === b)); renderEstimates(); });
  seg('dhcpOp', v => { S.dhcp.op = v; });
  for (const [id, key] of [['dnsMode', 'dns'], ['tdMode', 'td']]) {
    $('#' + id).innerHTML = MODES.map(m => `<button data-v="${m.v}">${m.label}</button>`).join('');
    seg(id, v => { S[key].mode = v; renderTraffic(derive()); });
  }
  $('#qType').innerHTML = ['A', 'AAAA', 'TXT', 'MX', 'PTR', 'CNAME', 'NS', 'SRV'].map(q => `<option>${q}</option>`).join('');
  ['dnsLimit', 'dnsDur', 'dnsRate', 'tdLimit', 'tdDur', 'tdRate', 'dhcpCount'].forEach(bindRange);
  $$('.tab').forEach(t => t.onclick = () => { $$('.tab').forEach(x => x.classList.toggle('on', x === t)); $$('.tabpane').forEach(p => p.classList.toggle('on', p.id === `tab-${t.dataset.tab}`)); store.set('ib.tab', t.dataset.tab); });
  const saved = store.get('ib.tab'); if (saved) $(`.tab[data-tab="${saved}"]`)?.click();
  ['dns', 'td', 'dhcp', 'full'].forEach(runLabel);
}
function renderTraffic(x) {
  const ban = $('#trafficBanner'), data = x.s.data || {};
  if (!base()) ban.innerHTML = banner('warn', 'box', 'No workspace selected', '', '<button class="btn sm" data-goto="install">Go to step 1</button>');
  else if (!x.d && x.s.local_record_detected) ban.innerHTML = unverifiedBanner(x);
  else if (!x.ready) ban.innerHTML = banner('warn', 'rocket', 'Traffic needs a DEMO READY deployment', 'Queries go only to this deployment\'s NIOS-XaaS service IP. Finish provisioning first.', '<button class="btn sm" data-goto="provision">Go to step 3</button>');
  else if (data.assets == null) ban.innerHTML = banner('', 'db', 'No devices collected yet', 'Devices are collected automatically once the deployment is ready, and again by every <b>Generate demo traffic</b> run. If none are found, DNS and Threat Defense are skipped and synthetic DHCP still runs.');
  else ban.innerHTML = banner('ok', 'target', `Target: NIOS-XaaS ${esc(x.d.service_ip)}`, `${esc(data.assets)} devices and ${esc(data.tide_domains ?? 0)} threat domains are available.`);
  const why = !x.ready ? 'Requires a DEMO READY deployment' : x.running ? 'Another operation is running' : '';
  ['leasesBtn'].forEach(id => gate($('#' + id), !!why, why));
  // A schedule is started even while a run is going: its first run waits for that one to end.
  const sch = x.s.schedule;
  for (const k of ['dns', 'td', 'dhcp', 'full']) { const rpt = +($(`#${k}Every`)?.value || 0); gate($(`#${k}Run`), !x.ready || (!rpt && x.running), why); }
  setHTML($('#schedBar'), sch ? banner('run', 'clock', `Repeating${sch.auto ? ' (default)' : ''}: ${esc(sch.label)} every ${esc(everyText(sch.every_minutes))}`,
    `${esc(sch.runs)} run${sch.runs === 1 ? '' : 's'} so far · ${sch.next_in > 0 ? `next run in <b>${esc(fmtDur(sch.next_in))}</b>` : 'next run starting'} · stops ${esc(new Date(sch.until * 1000).toLocaleString())}${sch.waiting ? `<br><small>${esc(sch.waiting)}</small>` : ''}<br><small>Keeps running with the browser closed. Stops by itself at that time or when the deployment expires. A stopped schedule is not restarted for this deployment; choosing Repeat on any card replaces this schedule.</small>`,
    '<button class="btn sm" id="schedStop">Stop schedule</button>') : '');
  const ss = $('#schedStop'); if (ss) ss.onclick = () => busy(ss, 'Stopping…', async () => { try { await wsApi('/schedule/stop', { method: 'POST', body: {} }); toast('Schedule stopped'); await refresh(); } catch (e) { reportError(e); } });
  const v = S.cfg?.values || {}, ins = S.insights || {}, tr = ins.traffic || {}, hp = tr.helpers || {}, dh = tr.dhcp || {};
  // Device identity: the deployment's configured mode until the SE picks one for this session.
  const deflt = tr.dns_source_mode || v['telemetry_integration.dns_source_mode'] || 'edns';
  // Device-IP (spoof) queries leave with the device's IP; AWS drops them while the controller's source/destination check is on.
  const path = (x.r?.checks || []).find(c => c.name === 'Traffic path from this controller');
  setHTML($('#pathNote'), deflt === 'spoof' && path?.state === 'fail' ? banner('warn', 'alert', 'DNS and Threat Defense queries will not reach NIOS-XaaS yet',
    'They are sent with each device\'s IP as the source, and AWS drops them while this controller\'s source/destination check is on. Ask the administrator to turn the check off. DHCP is not affected.') : '');
  for (const [id, key] of [['dnsMode', 'dns'], ['tdMode', 'td']]) {
    const cur = S[key].mode || deflt, m = MODES.find(z => z.v === cur);
    $$(`#${id} button`).forEach(b => b.classList.toggle('on', b.dataset.v === cur));
    const helper = cur !== 'spoof' ? '' : !hp.dnssend ? ' <b style="color:var(--bad)">The ibdemo-dnssend helper is not installed in this runtime; rebuild the image.</b>'
      : hp.checked && !hp.ok ? ` <b style="color:var(--bad)">Helper check failed: ${esc(hp.detail)}</b>` : hp.ok ? ' <span style="color:var(--ok)">✓ Helper ready.</span>' : '';
    $('#' + id + 'Help').innerHTML = `${esc(m?.help || '')}${S[key].mode ? '' : ' (configured default)'}${helper}`;
  }
  // One test query: devices with a usable IP from the discovered inventory.
  const devs = (ins.discovery?.devices || []).filter(r => r.dns);
  const sel = $('#qAsset'), keep = sel.value;
  const opts = devs.length ? devs.map(r => `<option value="${esc(r.asset_id)}">${esc(r.hostname || r.asset_id)} · ${esc(r.ip)}</option>`).join('') : '<option value="">Discover devices first (step 5)</option>';
  if (sel._opts !== opts) { sel._opts = opts; sel.innerHTML = opts; if (keep && devs.some(r => r.asset_id === keep)) sel.value = keep; }
  gate($('#qRun'), !!why || !devs.length, why || 'Discover devices first');
  setHTML($('#dnsRuns'), runCards('dns'));
  setHTML($('#tdRuns'), runCards('threat-defense'));
  const t = ins.tide;
  $('#tdDomSub').textContent = t ? `${num(t.count)} domains from the TIDE snapshot taken ${when(t.fetched_at)}` : 'Fetched automatically by the next demo traffic run';
  // A scenario that needs blocked or suspicious domains is offered only when the TIDE snapshot has some.
  const sets = t?.scenario_sets, need = { 'blocked-domain': 'blocked', 'suspicious-domain': 'suspicious' };
  $$('#tdScen button').forEach(b => {
    const k = need[b.dataset.s], none = !!(sets && k && !sets[k]);
    b.disabled = none; b.title = none ? `The TIDE snapshot has no ${k} domains for this scenario` : '';
    if (none && S.td.scenario === b.dataset.s) { S.td.scenario = 'mixed-workload'; $$('#tdScen button').forEach(x => x.classList.toggle('on', x.dataset.s === 'mixed-workload')); }
  });
  setHTML($('#tdDomains'), t?.sample?.length ? t.sample.slice(0, 10).map(s => `<li>${esc(s.name)}<small>${esc(s.category || '')}</small></li>`).join('') : '<li class="faint">No snapshot yet.</li>');
  const provider = dh.provider === 'dras' ? 'dras (capability-scoped)' : dh.provider === 'built-in' ? 'built-in relay (needs root)' : (dh.provider || '—');
  $('#dhcpFacts').innerHTML = fact('DHCP server', dh.server || x.d?.service_ip || '—') + fact('Relay (giaddr)', dh.relay || 'auto-detected')
    + fact('Scope', (dh.subnets || []).join(', ') || '—')
    + fact('Range', (dh.ranges || []).join(', ') || '—')
    + fact('IP space', dh.ip_space || x.d?.deployment_id || '—') + fact('MAC prefix', dh.mac_prefix || '—') + fact('Sent by', provider);
  const dr = (ins.runs || []).filter(r => r.kind === 'dhcp').slice(0, 20);
  // DORA per client: Discover and Request sent, Offer and ACK (or NAK) received. Older results have no counts.
  const dora = r => { const d = r.dora || {}; if (!Object.keys(d).length) return '—';
    return `D${d.discover ?? 0} · O${d.offer ?? 0} · R${d.request ?? 0} · ${d.nak ? `NAK${d.nak}` : `A${d.ack ?? 0}`}`; };
  $('#dhcpFacts').innerHTML += fact('Latest run', latestDhcpRun((ins.runs || []).filter(r => r.kind === 'dhcp')));
  setHTML($('#dhcpRuns'), dr.length
    ? `<thead><tr><th>Client</th><th>Exchange</th><th>Result</th><th>DORA</th><th>MAC</th><th>Lease / offer</th><th class="hide-sm">Detail</th><th class="hide-sm">When</th></tr></thead><tbody>${dr.map(r => `<tr><td><b>${esc(r.asset_id)}</b></td><td>${esc(r.operation)}${r.dry_run ? ' <small class="faint">dry run</small>' : ''}</td><td class="${r.ok ? 'ok' : 'bad'}">${r.ok ? 'ok' : 'failed'}</td><td class="num mono">${esc(dora(r))}</td><td class="num mono">${esc(r.mac || '—')}</td><td class="num mono">${esc(r.ip || '—')}</td><td class="hide-sm">${esc(r.message || '')}</td><td class="hide-sm num">${esc(when(r.timestamp))}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="tbl-foot">No DHCP clients yet. Results appear here after each run.</td></tr></tbody>');
}
/* Totals of the newest DHCP run only, split by exchange (request, renew, discover), never mixed across runs.
 * Results carry a run id; older results without one are grouped by time (within 10 minutes of the newest). */
function latestDhcpRun(all) {
  const top = all[0]; if (!top) return '—';
  const rows = top.run ? all.filter(r => r.run === top.run)
    : all.filter(r => !r.run && !!r.dry_run === !!top.dry_run && Math.abs(Date.parse(top.timestamp) - Date.parse(r.timestamp)) < 600000);
  const order = ['request', 'discover', 'renew', 'release'];
  const ops = [...new Set(rows.map(r => r.operation))].sort((a, b) => order.indexOf(a) - order.indexOf(b));
  const parts = ops.map(op => {
    const rs = rows.filter(r => r.operation === op), bad = rs.filter(r => !r.ok).length;
    const t = rs.reduce((a, r) => { for (const k of ['discover', 'offer', 'request', 'ack', 'nak']) a[k] += (r.dora || {})[k] || 0; return a; }, { discover: 0, offer: 0, request: 0, ack: 0, nak: 0 });
    if (op === 'request' || op === 'discover') {
      const seen = rs.filter(r => r.lease_check === 'confirmed').length;
      return `${rs.length} client(s): ${t.discover} Discover · ${t.offer} Offer` + (op === 'request' ? ` · ${t.request} Request · ${t.ack} ACK` : '')
        + (t.nak ? ` · ${t.nak} NAK` : '') + ` · ${bad} failed` + (seen ? ` · ${seen} in portal` : '');
    }
    return `${op}: ${rs.length - bad}/${rs.length} ok`;
  });
  return (top.dry_run ? 'dry run · ' : '') + parts.join(' · ');
}
function useDemoZone() {
  const recs = (S.state?.mapping?.dns?.records || []).map(r => r.name).filter(Boolean);
  if (!recs.length) { toast('The demo zone is not mapped yet. It is mapped automatically after the deployment is READY (step 4).', 'warn'); return; }
  $('#dnsDomains').value = recs.join('\n');
  toast(`Custom domains set to the ${recs.length} record(s) of ${S.state.mapping.dns.zones?.[0] || 'the demo zone'}.`);
}
function renderSvcStatus(x) {
  const el = $('#svcStatus'); if (!el) return;
  const v = S.cfg?.values || {};
  const state = on => !on ? 'Off (change it in step 2)' : x.ready ? 'On' : x.d ? 'Enabled by this deployment' : 'Switched on when you deploy';
  el.innerHTML = [['DNS', v['services.dns_enabled']], ['DHCP', v['services.dhcp_enabled']],
    ['Threat Defense', v['services.threat_defense_enabled'] ? `${state(true)}${v['services.security_policy'] ? ` · policy ${v['services.security_policy']}` : ''}` : null]]
    .map(([k, on]) => fact(k, typeof on === 'string' ? on : on === null ? state(false) : state(!!on))).join('');
}
/* Full demo: the stages `demo traffic` runs, in order (backend orchestrator/runner.py). Zones and the DHCP network
 * appear only when enabled in config; the live list always comes from the run's own output. */
const PLAN_STAGES = [
  ['Deployment readiness', 'Runs only against this confirmed deployment'],
  ['Asset discovery', 'A fresh device inventory every run'],
  ['Threat intelligence (TIDE)', 'Fetched if no snapshot exists yet'],
  ['Asset correlation', 'DNS and Threat Defense are skipped if no device is eligible'],
  ['Test zones: create and verify the server is authoritative', 'Created if missing'],
  ['DHCP network: create subnet/range and assign the server', 'Created if missing'],
  ['Normal DNS activity', 'Sent as the discovered devices'],
  ['Internal-domain queries (server acts as authoritative)', 'Queries for the demo zone'],
  ['Threat Defense scenarios', 'Approved TIDE threat domains'],
  ['Synthetic DHCP traffic', 'DORA from generated clients; runs even with no devices'],
  ['Portal verification checklist', 'What to show in the Infoblox Portal'],
];
const stripNum = n => String(n || '').replace(/^\d+\.\s*/, '');
const stageTitle = n => { const t = stripNum(n); const m = t.match(/^([^:(]+)[:(]\s*(.*?)\)?$/); return m ? [m[1].trim(), m[2]] : [t, '']; };
const STAGE_MARK = { ok: ['ok', 'Done'], warn: ['warn', 'Warning'], failed: ['bad', 'Failed'], skipped: ['', 'Skipped'], run: ['run', 'Running'], interrupted: ['bad', 'Interrupted'], pending: ['', 'Pending'] };
function stageRows(rows) {
  return rows.map(st => {
    const [cls, word] = STAGE_MARK[st.status] || ['', st.status];
    const [title, sub] = stageTitle(st.name);
    const det = st.detail || sub;
    return `<li class="${st.status === 'ok' ? 'ok' : st.status === 'failed' || st.status === 'interrupted' ? 'failed' : ''}" style="${st.status === 'pending' || st.status === 'skipped' ? 'opacity:.6' : ''}">${si(cls)}<div class="st-body"><b>${esc(title)}</b>${det ? `<div class="det">${esc(det)}</div>` : ''}</div><span class="pill ${cls === 'bad' ? 'bad' : cls}">${word}</span></li>`;
  }).join('');
}
// The modules the customer sees, from a finished run's stages.
function moduleSummary(stages) {
  const pick = re => stages.filter(s => re.test(stripNum(s.name)));
  const word = xs => !xs.length ? null : xs.some(s => s.status === 'failed' || s.status === 'interrupted') ? '✗ failed' : xs.every(s => s.status === 'skipped') ? 'skipped' : xs.some(s => s.status === 'warn') ? '⚠ warnings' : '✓ done';
  return [['DNS', pick(/Normal DNS|Internal-domain/)], ['Threat Defense', pick(/Threat Defense/)], ['DHCP', pick(/Synthetic DHCP/)]]
    .map(([k, xs]) => [k, word(xs)]).filter(([, w]) => w).map(([k, w]) => `${k} ${w}`).join(' · ');
}
function renderFullResult(x) {
  x = x || derive();
  const list = $('#fullSteps'); if (!list) return;
  const j = x.j, live = j && j.action === 'traffic' ? j : null, last = S.insights?.last_demo;
  const skip = $('#fullSkipDhcp').checked;
  const plan = (last?.steps?.length ? last.steps.map(st => [st.name]) : PLAN_STAGES).map(([n, d]) => ({ name: stripNum(n), detail: d || '' }));
  let rows, pct = null, pill = ['', 'Not run yet'], sub = 'No demo traffic run yet. Select Generate demo traffic: every stage below then shows its progress.', now = '';
  if (live) {
    const seen = (live.stages || []).map(st => ({ ...st, name: stripNum(st.name) }));
    const pending = plan.filter(p => !seen.some(st => st.name === p.name)).map(p => ({ ...p, status: 'pending', detail: /Synthetic DHCP/.test(p.name) && skip ? 'Skipped (Skip DHCP)' : p.detail }));
    rows = live.running ? [...seen, ...pending] : seen;
    const done = seen.filter(st => !['run', 'pending'].includes(st.status)).length, total = Math.max(rows.length, 1);
    pct = live.running ? Math.min(99, Math.round((done + (seen.some(st => st.status === 'run') ? 0.5 : 0)) / total * 100)) : 100;
    const cur = seen.find(st => st.status === 'run');
    if (live.running) {
      pill = ['run', `Running · ${fmtDur(live.elapsed)}`];
      sub = `${live.label} · stage ${done + 1} of ${total}`;
      now = banner('run', 'sync', cur ? `Now: ${esc(stageTitle(cur.name)[0])}` : 'Starting…', 'Each stage turns green when it finishes. You can switch steps or close the browser; the run continues.');
    } else {
      const ok = live.returncode === 0, failed = seen.some(st => st.status === 'failed' || st.status === 'interrupted');
      const mods = moduleSummary(seen);
      pill = ok && !failed ? ['ok', 'Completed'] : ok ? ['warn', 'Completed with failures'] : ['bad', `Stopped (exit ${live.returncode})`];
      sub = `${live.label} · finished in ${fmtDur(live.elapsed)}`;
      now = ok ? banner(failed ? 'warn' : 'ok', failed ? 'alert' : 'check', `Demo traffic completed${mods ? `: ${esc(mods)}` : ''}`,
        `${/dry run/i.test(live.label) ? 'Dry run: nothing was sent.' : 'Allow 5–10 minutes before showing the Infoblox Portal dashboards; they aggregate activity.'}`)
        : banner('bad', 'x', 'Demo traffic stopped before finishing', 'See the failed stage below and the live console for the reason. Running it again starts a fresh run.');
    }
  } else if (last) {
    rows = (last.steps || []).map(st => ({ name: st.name, status: st.status, detail: st.detail }));
    const tone = /FAILURES|BLOCKED/.test(last.result) ? 'bad' : /SKIPPED|WARNINGS/.test(last.result) ? 'warn' : 'ok';
    pill = [tone, last.result || last.status]; pct = 100;
    const d = last.discovery || {};
    sub = `Last run ${when(last.finished)} · ${d.discovered ?? '—'} devices discovered, ${d.eligible ?? '—'} eligible${last.dry_run ? ' · dry run' : ''}`;
  } else rows = plan.map(p => ({ ...p, status: 'pending', detail: /Synthetic DHCP/.test(p.name) && skip ? 'Skipped (Skip DHCP)' : p.detail }));
  setHTML(list, stageRows(rows));
  setHTML($('#fullNow'), now);
  const p = $('#fullResultPill'); p.className = `pill ${pill[0]}`; p.textContent = pill[1];
  $('#fullResultSub').textContent = sub;
  $('#fullBar').style.width = `${pct ?? 0}%`; $('#fullPct').textContent = pct == null ? '—' : `${pct}%`;
  $('#fullBarWrap').classList.toggle('run', !!live?.running);
}
/* Single-module runs (DNS, Threat Defense, DHCP tabs): progress while running, then a completion banner. */
const MODULES = { dns: { re: /^DNS queries/, kind: 'dns', name: 'DNS queries' }, td: { re: /^Threat Defense/, kind: 'threat-defense', name: 'Threat Defense scenario' }, dhcp: { re: /^DHCP ·/, kind: 'dhcp', name: 'DHCP traffic' } };
function renderModuleRuns(x) {
  const j = x.j;
  for (const [key, m] of Object.entries(MODULES)) {
    const el = $(`#${key}Live`); if (!el) continue;
    if (!j || j.action !== 'telemetry' || !m.re.test(j.label || '')) { setHTML(el, ''); continue; }
    const planned = S.moduleRun?.id === j.id ? S.moduleRun.duration : null;
    if (j.running) {
      const pct = planned ? Math.min(99, Math.round(j.elapsed / planned * 100)) : null;
      setHTML(el, `<div class="card modcard"><div class="row"><div class="spacer"><b>${esc(j.label)}</b><div class="sub">${planned ? `About ${fmtDur(Math.max(0, planned - j.elapsed))} left` : 'Sending…'} · ${fmtDur(j.elapsed)} elapsed</div></div><span class="pill run"><span class="dot"></span>Running</span></div>`
        + `<div class="row" style="margin-top:10px"><div class="progress spacer run"><span style="width:${pct ?? 100}%"></span></div><b class="mono">${pct == null ? '' : pct + '%'}</b></div></div>`);
    } else {
      const ok = j.returncode === 0, r = (S.insights?.runs || []).find(z => z.kind === m.kind);
      const figs = r && m.kind !== 'dhcp' ? ` ${num(r.total || 0)} ${r.source_mode === 'spoof' ? 'sent' : `queries, ${num(r.answered || 0)} answered`}, ${num(r.failed || 0)} failed.` : '';
      setHTML(el, ok ? banner('ok', 'check', `${esc(m.name)} completed in ${fmtDur(j.elapsed)}`, `${esc(j.label)}.${figs} Results are listed below; the portal shows them after a few minutes.`)
        : banner('bad', 'x', `${esc(m.name)} stopped (exit ${esc(j.returncode)})`, 'See the live console for the reason.'));
    }
  }
}
async function runTraffic(kind, btn) {
  const body = {};
  if (kind === 'dns') {
    Object.assign(body, { profile: S.dns.profile, query_types: [...S.dns.types], limit: +$('#dnsLimit').value, duration: +$('#dnsDur').value, rate: +$('#dnsRate').value, dry_run: $('#dnsDry').checked,
      domains: $('#dnsDomains').value.split(/[\s,]+/).map(s => s.trim()).filter(Boolean), ...(S.dns.mode ? { source_mode: S.dns.mode } : {}) });
  } else if (kind === 'td') {
    Object.assign(body, { scenario: S.td.scenario, limit: +$('#tdLimit').value, duration: +$('#tdDur').value, rate: +$('#tdRate').value, dry_run: $('#tdDry').checked,
      ...(S.td.mode ? { source_mode: S.td.mode } : {}) });
  } else if (kind === 'dhcp') {
    Object.assign(body, { count: +$('#dhcpCount').value, operation: S.dhcp.op, dry_run: $('#dhcpDry').checked });
  } else {
    Object.assign(body, { dry_run: $('#fullDry').checked, skip_dhcp: $('#fullSkipDhcp').checked });
  }
  const every = +($(`#${kind}Every`)?.value || 0);
  if (every) {
    if (body.dry_run) { toast('A schedule sends real traffic. Turn off Dry run to repeat it.', 'warn'); return; }
    const hours = +$(`#${kind}Hours`).value, cur = derive().s.schedule;
    if (cur && !(await modal({ title: 'Replace the current schedule?', icon: 'clock', ok: 'Replace schedule',
      body: `<p>A workspace has one repeating schedule. <b>${esc(cur.label)}</b> every ${esc(everyText(cur.every_minutes))} (${esc(cur.runs)} run${cur.runs === 1 ? '' : 's'} so far) stops, and the new one starts.</p>` }))) return;
    await busy(btn, 'Scheduling…', async () => {
      try {
        await wsApi('/schedule', { method: 'POST', body: { action: kind === 'full' ? 'traffic' : kind, body, every_minutes: every, hours } });
        toast(`Scheduled every ${esc(everyText(every))} for ${esc(hoursText(hours))}. The first run starts within a minute.`); await refresh();
      } catch (e) { reportError(e, 'Schedule: '); }
    });
    return;
  }
  await busy(btn, 'Starting…', async () => {
    try {
      const j = await runAction(kind === 'full' ? 'traffic' : kind, body);
      if (j?.id && body.duration) S.moduleRun = { id: j.id, duration: body.duration };
    } catch (e) { reportError(e, 'Traffic: '); }
  });
}

async function sendTestQuery() {
  const body = { asset_id: $('#qAsset').value, name: $('#qName').value.trim(), qtype: $('#qType').value, ...(S.dns.mode ? { source_mode: S.dns.mode } : {}) };
  if (!body.asset_id) { toast('No devices yet: run Generate demo traffic, or Refresh devices under Devices and threat intelligence.', 'warn'); return; }
  await busy($('#qRun'), 'Sending…', async () => { try { await runAction('dnsquery', body); } catch (e) { reportError(e, 'Test query: '); } });
}

/* ------------------------------------------------------------------ jobs + console */
async function runAction(action, body = {}) {
  const j = await wsApi(`/run/${action}`, { method: 'POST', body });
  if (j && j.id) { S.state = { ...(S.state || {}), job: j }; S.lastJob = { id: j.id, running: true }; toast(`Started: <b>${esc(j.label || action)}</b>`); openConsole(true); }
  await refresh();
  return j;
}
async function stopJob() {
  const j = derive().j; if (!j?.running) return;
  const ok = await modal({ title: `Interrupt “${j.label}”?`, tone: 'danger', ok: 'Interrupt', icon: 'alert',
    body: j.action === 'deploy' ? '<p>Checkpointed resources are <b>not</b> deleted. Resume later from step 3; do not use Deploy new to resume.</p>' : '<p>The running operation receives an interrupt signal and stops at the next safe point.</p>' });
  if (!ok) return;
  try { await wsApi('/job/stop', { method: 'POST', body: {} }); toast('Interrupt sent', 'warn'); await refresh(); } catch (e) { reportError(e); }
}
function lineClass(l) {
  if (/^\+ |^\$ /.test(l)) return 'l-cmd';
  if (/✗|\bERROR\b|Traceback|\bFAILED\b|exit code [1-9]/i.test(l)) return 'l-bad';
  if (/⚠|\bWARN(ING)?\b|ATTENTION/i.test(l)) return 'l-warn';
  if (/✓|\bOK\b|DEMO READY|DOCTOR OK|completed/i.test(l)) return 'l-ok';
  if (/^(Deployment ID|Mode|Infoblox NIOS|PLAN)/.test(l)) return 'l-head';
  if (/⠋|Waiting|Provisioning|Updating/.test(l)) return 'l-run';
  return '';
}
let lastLogSig = '';
function renderConsole(x) {
  const j = x.j, pill = $('#jobPill');
  if (!j) { pill.className = 'pill'; pill.textContent = 'Idle'; $('#jobLabel').textContent = 'No operation running'; $('#jobTime').textContent = ''; }
  else {
    const ok = j.returncode === 0, attn = j.returncode === EXIT_ATTENTION;
    pill.className = `pill ${j.running ? 'run' : ok ? 'ok' : attn ? 'warn' : 'bad'}`;
    pill.innerHTML = j.running ? '<span class="dot"></span>Running' : ok ? 'Completed' : attn ? 'Attention' : `Exit ${esc(j.returncode)}`;
    $('#jobLabel').textContent = j.label || j.action;
    $('#jobTime').textContent = fmtDur(j.elapsed);
  }
  gate($('#stopBtn'), !x.running, 'Nothing running');
  const lines = j?.log_tail || [];
  const sig = `${j?.id}|${lines.length}|${lines[lines.length - 1] || ''}`;
  if (sig !== lastLogSig) {
    lastLogSig = sig;
    const pre = $('#log'), atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.innerHTML = lines.length ? lines.map(l => { const c = lineClass(l); return c ? `<span class="${c}">${esc(l)}</span>` : esc(l); }).join('\n') : (j ? 'Waiting for output…' : 'Waiting for activity…');
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  }
}
function openConsole(open) {
  const c = $('#console');
  c.classList.toggle('open', open ?? !c.classList.contains('open'));
  if (c.classList.contains('open')) { const pre = $('#log'); pre.scrollTop = pre.scrollHeight; }
}
function trackJob() {
  const j = S.state?.job;
  if (!j) return;
  const prev = S.lastJob;
  if (prev && prev.id === j.id && prev.running && !j.running) {
    const ok = j.returncode === 0, attn = j.returncode === EXIT_ATTENTION;
    const attnMsg = j.action === 'cleanup' ? 'AWS cleaned; the NIOS-XaaS service still needs removing (see step 4)' : 'stopped in a resumable attention state; state preserved (see step 3)';
    toast(`${esc(j.label || j.action)} ${ok ? 'completed' : attn ? attnMsg : `finished with exit code ${esc(j.returncode)}`}`, ok ? '' : attn ? 'warn' : 'bad');
    if ((j.action === 'deploy' || j.action === 'cleanup') && j.kind !== 'plan') { reverify(); loadConfig(); }
    if (j.action === 'telemetry' || j.action === 'traffic') { S.insightsDue = true; S.notifyInventory = ok; }   // new inventory or run results
    if (j.action === 'uipam') S.ipamDue = true;
  } else if ((!prev || prev.id !== j.id) && j.running) openConsole(true);
  S.lastJob = { id: j.id, running: j.running };
}

/* ------------------------------------------------------------------ 6 Universal IPAM story (feature flag uipam) */
// Five chapters, one customer question each. Each card says where to look in the Portal, one line to say and the value.
// Whether a card is proven comes from the kit's evidence (integrations/uipam), graded like its proof_state: a card is
// "Proven" only when its objects were read back with the expected outcome in THIS run and its UI check was ticked.
const IPAM_RANK = { 'not run': 0, 'request accepted': 1, 'read-back confirmed': 2, 'ui verified': 3, failed: -1 };
// Tone only (card border and tab dot). No status words are shown to the presenter.
const PROOF = {
  'CONFIRMED THIS RUN': ['ok'], 'UI CHECK REQUIRED': ['warn'], 'NOT VERIFIED THIS RUN: USE FALLBACK': ['bad'], 'OPERATOR CHECK': [''], 'REHEARSAL DATA ONLY': [''],
};
const IPAM_CH = [
  { n: '01', theme: 'Visibility', q: 'What networks exist, and where did the information come from?', scene: 'S1',
    story: 'An incident names a network. Microsoft, NIOS, cloud and SD-WAN each hold part of the picture, and finding where to start takes several teams.' },
  { n: '02', theme: 'Governance', q: 'How do these networks fit into our enterprise plan?', scene: 'S2',
    story: 'West and East allocate independently. Both follow their process, and they still collide.' },
  { n: '03', theme: 'Resource planning', q: 'What can teams use, and what must we protect?', scene: 'S3',
    story: 'Day-to-day requests quietly consume the space held for strategic projects.' },
  { n: '04', theme: 'Business transformation', q: 'How can we integrate new infrastructure safely?', scene: 'S4',
    story: 'An acquisition closes. Both companies use the same ranges, in separate realms, so nothing flags the clash yet.' },
  { n: '05', theme: 'Operational efficiency', q: 'How can administrators make better daily decisions?', scene: 'S5',
    story: 'Thousands of subnets. Administrators need answers, not lists.' },
];
const IPAM_OPEN = 'Who understands the complete enterprise address space?';
const IPAM_CLOSE = 'We are not replacing your tools. We close the gap between them, so you manage address space as one strategic resource.';
// Per beat: where to look, the objects to point at, one line to say, the value, and a diagram. fx = fixture names.
const IPAM_CARDS = {
  '1.1': { title: 'One starting point, source kept', where: ['IPAM', 'View: Address Space', 'Provider', 'IP space', 'Address block', 'Subnet'],
    say: 'Your teams keep their tools. Here is one place to start, and it still shows where each network came from.',
    value: 'Less time finding where an investigation starts.', dia: () => ipamDia.sources() },
  '1.2': { title: 'Same prefix, two places', where: ['Address Space', 'Filter: Subnet IS 10.10.1.0/24', 'Read the IP SPACE column'],
    objs: fx => [`10.10.1.0/24 · ${fx.west}`, `10.10.1.0/24 · ${fx.lab}`],
    say: 'The same range shows up in two IP spaces. Before acting we ask: one network, or two? The IP space column tells us.',
    value: 'No changes based on a misread inventory.', dia: () => ipamDia.pair('IP space West', '10.10.1.0/24', 'IP space Lab', '10.10.1.0/24', 'o', 'Same prefix, two IP spaces') },
  '2.1': { title: 'One realm, one plan, separate teams', where: ['IPAM', 'View: Network', 'Realm', 'IP spaces'],
    objs: fx => [`Realm ${fx.corp}`, `10.10.1.0/24 · ${fx.west}`, `10.10.2.0/24 · ${fx.east}`],
    say: 'Each team keeps its own IP space. Put them in one realm and you get one address plan: federation and overlap checks work inside a realm.',
    value: 'Central address governance without centralising operations.', dia: fx => ipamDia.realm('Corporate realm', 'g', ['West', '10.10.1.0/24'], ['East', '10.10.2.0/24'], 'Separate IP spaces · one plan') },
  '2.2': { title: 'Existing overlaps, found early', where: fx => ['View: Network', `Realm ${fx.assess}`, '198.51.100.0/26', 'Hover the overlap icon'],
    objs: fx => [`${fx.copycorp} and ${fx.copyacq} are both in realm ${fx.assess}`, `198.51.100.0/26 · ${fx.copycorp}`, `198.51.100.0/26 · ${fx.copyacq}`],
    say: 'Inside one realm, overlaps that already exist are flagged before anyone connects the networks. A decision to make, not an alarm.',
    value: 'Fewer surprises in integration projects.', dia: fx => ipamDia.realm(`One realm: ${fx.assess}`, 'o', ['IP space CopyCorp', '198.51.100.0/26'], ['IP space CopyAcq', '198.51.100.0/26'], 'Same realm, same prefix: overlap flagged', 'r') },
  '2.3': { title: 'A new conflict, stopped', where: ['IPAM', 'Add Subnet 10.10.1.0/24 in East', 'Read the refusal'],
    objs: fx => [`10.10.1.0/24 · ${fx.west} (owner)`, `Try in ${fx.east}`, `Allowed in ${fx.lab} (no realm)`],
    say: 'East tries to take a range West already owns. The shared realm refuses it.',
    value: 'Mistakes stopped at creation, not found after deployment.', dia: () => ipamDia.stack([['n', 'West already owns', '10.10.1.0/24'], ['o', 'East requests 10.10.1.0/24'], ['r', 'Refused: existing delegation']]) },
  '2.4': { title: 'Reuse by design', where: ['View: Network', 'Overlapping Block 192.168.0.0/16', 'No overlap indicator'],
    objs: fx => [`192.168.1.0/24 · ${fx.west}`, `192.168.1.0/24 · ${fx.east}`, `Late declare on 10.10.5.0/24: refused`],
    say: 'Identical store networks are declared up front as an exception, so real conflicts still stand out.',
    value: 'Standard designs kept; exceptions visible and owned.', dia: () => ipamDia.realm('Overlapping Block 192.168.0.0/16', 'g', ['Store A', '192.168.1.0/24'], ['Store B', '192.168.1.0/24'], 'Declared reuse') },
  '3.1': { title: 'Four objects, four answers', where: fx => ['View: Network', `Realm ${fx.corp}`, 'Hover each block: type', 'Details panel'],
    objs: fx => ['Federated Block 10.211.0.0/16', `Delegation 10.211.1.0/24 → ${fx.west}`, 'Reserved Block 10.250.0.0/16', 'Overlapping Block 192.168.0.0/16'],
    say: 'What can be allocated, who owns a slice, what is held back, where reuse is allowed: each request is answered from the plan.',
    value: 'Short-term requests do not eat strategic space.', dia: () => ipamDia.stack([['g', 'Federated Block · can be allocated', '10.211.0.0/16'], ['b', 'Delegation · who owns the slice', '10.211.1.0/24 → West'], ['o', 'Reserved Block · held back', '10.250.0.0/16'], ['n', 'Overlapping Block · reuse allowed', '192.168.0.0/16']]) },
  '3.2': { title: 'Held space stays off-limits', where: ['IPAM', 'Add Subnet 10.250.1.0/24 in West', 'Read the result'],
    objs: fx => ['Reserved 10.250.0.0/16', `Try 10.250.1.0/24 in ${fx.west}`],
    say: 'This range is held for next year\'s cloud migration. A manual subnet inside it is refused in this lab.',
    value: 'Strategic plans protected; no redesign later.', dia: () => ipamDia.stack([['o', 'Reserved for cloud migration', '10.250.0.0/16'], ['n', 'Branch requests 10.250.1.0/24'], ['r', 'Refused']]) },
  '3.3': { title: 'Who owns this slice, and is it used?', where: fx => ['View: Network', `Realm ${fx.corp}`, 'Federated Block 10.211.0.0/16', '10.211.1.0/24', 'Details panel'],
    objs: fx => [`10.211.1.0/24 · ${fx.west}`, 'Utilization 0% · 256 addresses free'],
    say: 'An incident or a new request touches this range. The details panel names the owning team and shows the slice is still empty: someone to call first, and a slice to fill or reclaim before the next one is handed out.',
    value: 'The right team contacted first; idle allocations found before new space is consumed.', dia: () => ipamDia.tree('Federated Block 10.211.0.0/16', ['West owns', '10.211.1.0/24 · 0% used'], ['Next slice', 'unallocated']) },
  '4.1': { title: 'Two companies, two realms', where: ['View: Network', 'Corporate and acquired realms side by side'],
    objs: fx => [`198.51.100.0/26 · ${fx.west}`, `198.51.100.0/26 · ${fx.plant}`, '203.0.113.192/26: reserved vs reuse'],
    say: 'Each company sits in its own realm, its own namespace. The same range in both is not flagged, so the clash stays invisible until you look for it.',
    value: 'Both companies keep running under their own rules while the plan is built.', dia: fx => ipamDia.pair(`Realm ${fx.corp}`, '198.51.100.0/26 · West', `Realm ${fx.acq}`, '198.51.100.0/26 · Plant', 'n', 'Different realms: no overlap flag') },
  '4.2': { title: 'Read the conflicts from one table', where: fx => ['View: Network', `Realm ${fx.assess}`, 'Subnet table', 'Columns: IP SPACE · OVERLAP'],
    objs: fx => [`198.51.100.0/26 · ${fx.copycorp}`, `198.51.100.0/26 · ${fx.copyacq}`, 'Reuse declared on purpose (192.168.0.0/16) is not flagged'],
    say: 'In one realm, every undeclared clash is a row: same prefix, two IP spaces, Overlap Yes. That is the conflict list, with an owner on each side. Reuse we declared on purpose, like the store blocks, does not appear.',
    value: 'Every real conflict and its owners known before the cutover.', dia: () => ipamDia.realm('One assessment realm', 'o', ['IP space CopyCorp', '198.51.100.0/26'], ['IP space CopyAcq', '198.51.100.0/26'], 'Overlap Yes · two owners', 'r') },
  '4.3': { title: 'Give the plant a new range from the plan', where: fx => ['View: Address Space', 'NIOS-X', fx.copyacq, '203.0.113.64/26'],
    objs: fx => ['Clash today: 198.51.100.0/26 · Overlap Yes', 'Planned pool: 203.0.113.0/25', `New plant range: 203.0.113.64/26 · ${fx.copyacq}`],
    say: 'The clash is found, so the plant needs a new range. We take it from the planned pool, not from a spreadsheet, and record it against the plant\'s IP space. Everyone sees the target before any cutover, and nothing changes in production.',
    value: 'A named, planned target range instead of an ad-hoc choice.', dia: () => ipamDia.move(['Plant copy today', '198.51.100.0/26 · clashes with West'], ['Plant copy, planned range', '203.0.113.64/26 · from pool 203.0.113.0/25'], 'Planned on the copy · production untouched') },
  '5.1': { title: 'Filters answer questions', where: ['Any IPAM view', 'Filter bar (clear old chips first)'],
    objs: () => ['Subnet Usage IS IPAM / Discovered', 'Subnet IS 10.10.1.0/24 → IP space, realm', 'Subnet Tags IS site:west'],
    say: 'Managed or discovered? Where else does this prefix live, and who owns it? Two clicks each.',
    value: 'Less manual digging in daily work.', dia: () => '' },
  '5.2': { title: 'Subnet full, or pool full?', where: () => { const h = ipamDhcp(); return ['Address Space', h ? h.space : 'This deployment\'s IP space', h ? h.subnet : 'DHCP scope', 'Filter: IP Address Usage']; },
    objs: () => { const h = ipamDhcp(); return h ? [`Scope ${h.subnet} · ${h.usable} usable`, ...h.pools.map(p => `DHCP range ${p.text} · ${p.size} addresses`)] : ['DHCP scope appears once the deployment is mapped (step 4)']; },
    say: 'The subnet and its DHCP pool are different measures. Run the demo traffic: the pool fills while the subnet barely moves.',
    value: 'The right fix, not a subnet redesign.', dia: () => ipamDia.meter() },
};
const ipamDia = (() => {
  const C = { g: '#16a34a', o: '#d97706', r: '#dc2626', n: '#64748b', b: '#2563eb' };
  const box = (x, y, w, h, t, l1, l2 = '', dash = false) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="7" stroke="${C[t]}" fill="${C[t]}" fill-opacity=".08"${dash ? ' stroke-dasharray="5 3"' : ''}/>`
    + `<text x="${x + w / 2}" y="${y + h / 2 + (l2 ? -3 : 4)}" text-anchor="middle" font-size="11" font-weight="700" fill="#17252e">${esc(l1)}</text>`
    + (l2 ? `<text x="${x + w / 2}" y="${y + h / 2 + 12}" text-anchor="middle" font-size="10.5" fill="${C[t]}">${esc(l2)}</text>` : '');
  const line = (d, t = 'n') => `<path d="${d}" stroke="${C[t]}" fill="none" stroke-width="1.4"/>`;
  const svg = (h, body) => `<svg viewBox="0 0 300 ${h}" role="img" aria-hidden="true">${body}</svg>`;
  const label = (y, t, s) => `<text x="150" y="${y}" text-anchor="middle" font-size="11" font-weight="700" fill="${C[t]}">${esc(s)}</text>`;
  return {
    sources: () => svg(112, ['Microsoft', 'NIOS', 'Cloud', 'SD-WAN'].map((s, i) => box(i * 76, 0, 70, 30, 'n', s)).join('')
      + line('M35 30 V46 H263 V30 M111 30 V46 M187 30 V46 M150 46 V64') + box(40, 64, 220, 44, 'g', 'Universal IPAM', 'Provider › IP space › Network')),
    pair: (a1, a2, b1, b2, t, lab) => svg(100, box(0, 0, 142, 50, t, a1, a2) + box(158, 0, 142, 50, t, b1, b2) + line('M71 50 V66 H229 V50', t) + label(88, t, lab)),
    realm: (title, t, a, b, lab, inner) => svg(116, box(0, 0, 300, 116, t, '', '', true).replace(/<text[^>]*><\/text>/g, '') + `<text x="150" y="17" text-anchor="middle" font-size="11" font-weight="700" fill="${C[t]}">${esc(title)}</text>`
      + box(10, 28, 135, 46, inner || 'n', a[0], a[1]) + box(155, 28, 135, 46, inner || 'n', b[0], b[1]) + label(100, inner || t, lab)),
    stack: rows => svg(rows.length * 38 - 4, rows.map(([t, a, b], i) => box(0, i * 38, 300, 34, t, a, b)).join('')),
    tree: (p, a, b) => svg(104, box(40, 0, 220, 34, 'g', p) + line('M150 34 V48 H75 V60 M150 48 H225 V60', 'g') + box(0, 60, 150, 42, 'b', a[0], a[1]) + box(160, 60, 140, 42, 'n', b[0], b[1], true)),
    move: (a, b, note) => svg(122, box(0, 0, 300, 40, 'r', a[0], a[1]) + line('M150 40 V54 M145 49 L150 55 L155 49', 'g') + box(0, 56, 300, 40, 'g', b[0], b[1]) + `<text x="150" y="115" text-anchor="middle" font-size="10.5" fill="#64748b">${esc(note)}</text>`),
    options: () => svg(64, box(0, 0, 92, 60, 'n', 'Isolate', 'no routing') + box(104, 0, 92, 60, 'o', 'Scoped NAT', 'if approved') + box(208, 0, 92, 60, 'g', 'Renumber', '203.0.113.64/26')),
    meter: () => { const h = ipamDhcp(); if (!h) return ''; const pct = Math.max(1, Math.round(h.pool / h.usable * 100));
      return `<div class="ipam-meter"><div><span>Subnet ${esc(h.subnet)}</span><b>${h.usable} usable</b></div><div class="track"><i style="width:100%;background:#cfd8d3"></i></div>
      <div><span>DHCP pool</span><b>${h.pool} addresses · ${pct}%</b></div><div class="track"><i style="width:${pct}%"></i></div><small class="faint">Each synthetic DHCP client from step 5 takes one lease from this pool.</small></div>`; },
    meterOld: () => `<div class="ipam-meter"><div><span>Subnet utilization</span><b>19%</b></div><div class="track"><i style="width:19%"></i></div>
      <div><span>DHCP pool utilization</span><b class="bad-text">96%</b></div><div class="track"><i class="hot" style="width:96%"></i></div><small class="faint">Illustration: 48 leases, 50-address pool, /24 subnet</small></div>`,
  };
})();
// The deployment's own DHCP scope and range (state/mapping.json, step 4): the lab shows pool vs subnet on real demo data.
function ipamDhcp() {
  const h = S.state?.mapping?.dhcp; if (!h?.subnets?.length) return null;
  const ip = v => v.split('.').reduce((n, o) => n * 256 + (+o), 0), subnet = h.subnets[0], pre = +subnet.split('/')[1];
  const pools = (h.ranges || []).map(r => { const [lo, hi] = r.split('-'); return { text: r, size: hi ? ip(hi) - ip(lo) + 1 : 1 }; });
  return { space: h.ip_space, subnet, usable: Math.pow(2, 32 - pre) - 2, pools, pool: pools.reduce((n, p) => n + p.size, 0) };
}
const ipamEv = () => S.ipam?.evidence || null;
function ipamConfirmed(ev, sid, outcome) {
  const s = (ev.steps || []).find(t => t.sid === sid);
  if (!s || s.status === 'failed') return false;
  if (outcome === 'accepted' && !['accepted', 'observed'].includes(s.outcome)) return false;
  if (outcome === 'refused' && s.outcome !== 'refused') return false;
  return (IPAM_RANK[s.status] || 0) >= IPAM_RANK['read-back confirmed'];
}
function ipamProof(ev, b) {
  if (!ev) return null;
  if (ev.run?.environment === 'mock') return 'REHEARSAL DATA ONLY';
  const data = b.data || [], refused = b.refused || [], ui = b.ui || [];
  if (!data.length && !refused.length && !ui.length) return 'OPERATOR CHECK';
  if (!data.every(s => ipamConfirmed(ev, s, 'accepted')) || !refused.every(s => ipamConfirmed(ev, s, 'refused'))) return 'NOT VERIFIED THIS RUN: USE FALLBACK';
  const done = new Set(ev.attest?.ui_verified || []);
  return ui.every(u => done.has(u)) ? 'CONFIRMED THIS RUN' : 'UI CHECK REQUIRED';
}
const ipamCounts = ev => (ev?.steps || []).reduce((c, s) => (c[s.status] = (c[s.status] || 0) + 1, c), {});
async function loadIpam() {
  if (!S.health?.features?.uipam || !base()) return;
  try { S.ipam = await wsApi('/uipam'); S.ipamErr = null; } catch (e) { S.ipamErr = e.message; if (S.ipam === undefined) S.ipam = null; }
}
function renderIpam(x) {
  const panel = $('#p-ipam'); if (!panel || !S.health?.features?.uipam) return;
  const g = S.ipam, ev = ipamEv(), running = x.running && x.j?.action === 'uipam';
  if (!g) { setHTML($('#ipamLab'), S.ipamErr ? banner('bad', 'x', 'IPAM story unavailable', esc(S.ipamErr)) : banner('', 'info', 'Loading…')); return; }
  const env = ev?.run?.environment, mode = ev?.run?.mode, c = ipamCounts(ev), fx = g.fixtures || {};
  const att = new Set(ev?.attest?.ui_verified || []), total = (ev?.steps || []).length, rb = (c['read-back confirmed'] || 0) + (c['ui verified'] || 0);
  const [pt, pw] = running ? ['run', 'Running…'] : !ev ? ['', 'Lab not built'] : env === 'mock' ? ['', 'Rehearsal data'] : mode === 'imported' ? ['warn', 'Imported report'] : (c.failed ? ['warn', 'Built · attention'] : ['ok', 'Lab built']);
  const built = !!ev && mode !== 'imported', planned = !!g.planned_at;
  const act = running ? '' : built ? `<button class="btn sm" id="ipamVerify" data-ipam="verify">Verify</button><button class="btn sm ghost danger" id="ipamClean" data-ipam="cleanup">Clean up lab</button>`
    : planned ? '<button class="btn sm primary" id="ipamBuild" data-ipam="seed">Build lab</button>' : '<button class="btn sm primary" id="ipamPlan" data-ipam="plan">Plan</button>';
  setHTML($('#ipamLab'), `<div class="ipam-lab"><span class="pill ${pt}">${pw}</span>
    <span class="small muted">Lab objects <b class="mono">${esc(g.prefix || 'DEMO-')}*</b>${ev ? ` · ${rb}/${total} read back · ${att.size}/${(g.ui_ids || []).length} rehearsed` : ''}</span>
    <span class="spacer"></span><span class="ipam-btns">${act}</span></div>`);
  gate($('#ipamPlan'), x.running, 'Another operation is running');
  gate($('#ipamBuild'), x.running, 'Another operation is running');
  gate($('#ipamVerify'), x.running, 'Another operation is running');
  gate($('#ipamClean'), x.running || !ev?.created, 'Nothing created by a run of this deployment');

  // Nothing to show until the lab exists: the three steps, with the current one marked.
  if (!ev) {
    const step = (n, t, d, st) => `<div class="ipam-step ${st}"><span class="ipam-n">${st === 'done' ? ico('check', 14) : n}</span><div><b>${t}</b><p>${d}</p></div></div>`;
    setHTML($('#ipamChapters'), '');
    setHTML($('#ipamBody'), `<div class="ipam-steps"><h3>Build the lab, then the story appears</h3>
      ${step(1, 'Plan', 'Lists every object the story needs. No writes to the tenant.', planned ? 'done' : 'now')}
      ${step(2, 'Build lab', 'Creates all of them in one run, for all five themes, and reads each back.', planned ? 'now' : '')}
      ${step(3, 'Verify', 'Later, re-reads them (no writes) to confirm the lab is still intact before a session.', '')}</div>`);
    setHTML($('#ipamEvidence'), '<div class="empty"><b>No evidence yet</b>Build the lab to grade every card against the tenant.</div>');
    return;
  }

  // Chapter tabs: theme + question, with a dot for how much of it this run proved.
  const beatsOf = ch => (ev?.beats || []).filter(b => b.scene === ch.scene);
  const tone = ch => { if (!ev) return ''; const p = beatsOf(ch).map(b => ipamProof(ev, b)); return p.some(v => v.startsWith('NOT')) ? 'bad' : p.some(v => v === 'UI CHECK REQUIRED') ? 'warn' : p.every(v => v === 'CONFIRMED THIS RUN' || v === 'OPERATOR CHECK') ? 'ok' : ''; };
  const cur = IPAM_CH.find(ch => ch.n === S.ipamCh) || IPAM_CH[0];
  setHTML($('#ipamChapters'), IPAM_CH.map(ch => `<button class="ipam-ch ${ch === cur ? 'on' : ''}" data-ipam-ch="${ch.n}"><span class="ipam-n">${ch.n}</span><span><b>${esc(ch.theme)}</b><span>${esc(ch.q)}</span></span>${ev ? `<i class="ipam-dot ${tone(ch)}"></i>` : ''}</button>`).join(''));

  // The chapter: the story in one line, then one card per beat.
  const kitBeats = Object.fromEntries((ev?.beats || []).map(b => [b.id, b]));
  const ids = Object.keys(IPAM_CARDS).filter(id => id.startsWith(cur.n.slice(1) + '.'));
  setHTML($('#ipamBody'), `<div class="ipam-story"><span class="ipam-n big">${cur.n}</span><div><b>${esc(cur.q)}</b><p>${esc(cur.story)}</p></div></div>
    <div class="ipam-cards">${ids.map(id => ipamCard(id, kitBeats[id], ev, fx, att)).join('')}</div>
    ${cur.n === '05' ? `<div class="ipam-close">${ico('target', 16)}<span><b>Close:</b> ${esc(IPAM_CLOSE)}</span></div>` : ''}`);
  setHTML($('#ipamEvidence'), ev ? ipamOperator(ev, g) : '<div class="empty"><b>No evidence yet</b>Plan, then build the lab, to grade every card against the tenant.</div>');
}
function ipamCard(id, kb, ev, fx, att) {
  const card = IPAM_CARDS[id], p = kb ? ipamProof(ev, kb) : null, [tone] = p ? PROOF[p] : [''];
  const fallback = p?.startsWith('NOT') && kb?.fallback, objs = card.objs ? card.objs(fx, ev) : [];
  const ui = (kb?.ui || [])[0], mock = ev?.run?.environment === 'mock';
  return `<article class="ipam-card ${tone}">
    <header><span class="mono faint">${esc(id)}</span><h4>${esc(card.title)}</h4></header>
    ${card.dia(fx, ev) ? `<div class="ipam-dia">${card.dia(fx, ev)}</div>` : ''}
    <div class="ipam-where">${ico('eye', 14)}<span>${(typeof card.where === 'function' ? card.where(fx) : card.where).map(w => `<b>${esc(w)}</b>`).join('<i>›</i>')}</span></div>
    ${ipamShot(id)}
    ${objs.length ? `<div class="ipam-objs">${objs.map(o => `<code>${esc(o)}</code>`).join('')}</div>` : ''}
    <p class="ipam-say">“${esc(card.say)}”</p>
    ${fallback ? `<details class="ipam-fb"><summary>Alternative wording</summary><p>${esc(kb.fallback)}</p></details>` : ''}
    <div class="ipam-value">${ico('target', 14)}<span>${esc(card.value)}</span></div>
    ${ui ? `<label class="ipam-ui"><input type="checkbox" data-ipam-ui="${esc(ui)}" ${att.has(ui) ? 'checked' : ''} ${!ev || mock ? 'disabled' : ''} title="${!ev ? 'Build the lab first' : mock ? 'Only on a tenant run' : 'Tick once you have rehearsed this in the Portal'}"> Rehearsed</label>` : ''}
  </article>`;
}
// Portal screenshots per card: frontend/static/ipam-<card>[-n].png with captions in ipam-shots.json.
// GET /uipam lists them as shots: {card: [{url, note}]}.
const ipamShots = id => { const v = S.ipam?.shots?.[id]; return !v ? [] : (Array.isArray(v) ? v : [v]).map(x => typeof x === 'string' ? { url: x, note: '' } : x); };
function ipamShot(id) {
  const list = ipamShots(id);
  return list.length ? `<button class="ipam-shot" data-ipam-shot="${esc(id)}" title="${esc(list[0].note || 'Open the Portal screenshot')}"><img src="${esc(list[0].url)}" alt="Infoblox Portal: ${esc(IPAM_CARDS[id].title)}" loading="lazy"><span>${ico('eye', 12)} In the Portal${list.length > 1 ? ` · ${list.length} screens` : ''}</span></button>`
    : `<div class="ipam-shot none">${ico('eye', 12)} Portal screenshot not captured yet</div>`;
}
function ipamOperator(ev, g) {
  const tone = s => s.status === 'failed' ? 'bad' : (IPAM_RANK[s.status] || 0) >= 2 ? 'ok' : s.status === 'request accepted' ? 'warn' : '';
  return `<div class="row" style="gap:8px;margin-bottom:12px"><span class="small muted">Run <b class="mono">${esc(ev.run?.run_id)}</b> · ${esc(ev.run?.environment === 'mock' ? 'offline mock' : ev.run?.tenant_host || 'tenant')}</span><span class="spacer"></span>
      <button class="btn sm ghost" data-ipam-dl="presenter">Script</button><button class="btn sm ghost" data-ipam-dl="report">Report</button><button class="btn sm ghost" data-ipam-dl="attest">attest.json</button></div>
    ${(ev.findings || []).length ? `<ul class="ipam-find">${ev.findings.map(x => `<li class="${x.kind === 'failed' ? 'bad-text' : ''}"><b>${esc(x.kind)}</b> ${esc(x.text)}</li>`).join('')}</ul>` : ''}
    <div class="scroll"><table class="tbl"><thead><tr><th>Step</th><th>What</th><th>Expected</th><th>Observed</th><th>Evidence</th><th>Message</th></tr></thead><tbody>
      ${(ev.steps || []).map(s => `<tr><td class="mono small">${esc(s.sid)}</td><td>${esc(s.desc)}</td><td>${esc(s.expect)}</td><td>${esc(s.outcome || '—')}${s.http ? ` <span class="faint mono">${esc(s.http)}</span>` : ''}</td><td><span class="pill ${tone(s)}">${esc(s.status)}</span></td><td class="small muted">${esc(s.message || s.readback || '')}</td></tr>`).join('')}</tbody></table></div>`;
}
function ipamDownload(kind) {
  const ev = ipamEv(); if (!ev) return;
  const id = ev.run?.run_id || 'run', att = ev.attest?.ui_verified || [], fx = S.ipam?.fixtures || {};
  const kb = Object.fromEntries((ev.beats || []).map(b => [b.id, b]));
  let name, text, type = 'text/markdown';
  if (kind === 'attest') { name = `attest_${id}.json`; type = 'application/json'; text = JSON.stringify({ run_id: id, ui_verified: att, leases_confirmed: !!ev.attest?.leases_confirmed }, null, 2); }
  else if (kind === 'report') {
    name = `uipam_report_${id}.md`;
    text = `# Universal IPAM story: operator report\n\nRun ${id} · ${ev.run?.environment} · ${ev.run?.tenant_host || ''}\n\n| Step | What | Expected | Observed | Evidence | Message |\n|---|---|---|---|---|---|\n`
      + (ev.steps || []).map(s => `| ${s.sid} | ${s.desc} | ${s.expect} | ${s.outcome || ''} ${s.http || ''} | ${s.status} | ${(s.message || s.readback || '').replace(/\|/g, '/')} |`).join('\n')
      + `\n\n## Findings\n\n${(ev.findings || []).map(x => `- **${x.kind}** ${x.text}`).join('\n') || 'None.'}\n`;
  } else {
    name = `uipam_story_${id}.md`;
    text = `# Universal IPAM story\n\nOpen: ${IPAM_OPEN}\n` + IPAM_CH.map(ch => `\n## ${ch.n} ${ch.theme}: ${ch.q}\n\n${ch.story}\n` + Object.keys(IPAM_CARDS).filter(k => k.startsWith(ch.n.slice(1) + '.')).map(k => {
      const c = IPAM_CARDS[k], p = kb[k] ? ipamProof(ev, kb[k]) : '';
      return `\n### ${k} ${c.title}\n\n- Where: ${(typeof c.where === 'function' ? c.where(fx) : c.where).join(' › ')}\n${c.objs ? `- Objects: ${c.objs(fx, ev).join('; ')}\n` : ''}- Say: ${p.startsWith('NOT') && kb[k]?.fallback ? `(fallback) ${kb[k].fallback}` : c.say}\n- Value: ${c.value}\n`;
    }).join('')).join('') + `\nClose: ${IPAM_CLOSE}\n`;
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}
async function ipamAction(act) {
  const ev = ipamEv(), btn = { plan: '#ipamPlan', seed: '#ipamBuild', verify: '#ipamVerify', cleanup: '#ipamClean' }[act];
  if (act === 'cleanup') {
    const ok = await modal({ title: 'Delete the IPAM lab objects?', tone: 'danger', icon: 'trash', ok: 'Delete',
      body: `<p>Deletes only the ${esc(ev?.created || 0)} objects run <code>${esc(ev?.run?.run_id || '')}</code> created, and confirms each is gone.</p>`,
      confirmText: ev?.run?.run_id || '' });
    if (!ok) return;
  }
  const body = act === 'cleanup' ? { run_id: ev.run.run_id } : { mode: act, next_available: true, confirm: act === 'seed' };
  await busy($(btn), act === 'plan' ? 'Planning…' : act === 'seed' ? 'Starting…' : act === 'verify' ? 'Verifying…' : 'Deleting…', async () => {
    await wsApi(act === 'cleanup' ? '/uipam/cleanup' : '/uipam/run', { method: 'POST', body });
    await refresh();
  });
}
function bindIpam() {
  const p = $('#p-ipam'); if (!p) return;
  p.addEventListener('click', e => {
    const a = e.target.closest('[data-ipam]'); if (a && !a.disabled) { ipamAction(a.dataset.ipam).catch(err => toast(esc(err.message), 'bad')); return; }
    const d = e.target.closest('[data-ipam-dl]'); if (d) { ipamDownload(d.dataset.ipamDl); return; }
    const ch = e.target.closest('[data-ipam-ch]'); if (ch) { S.ipamCh = ch.dataset.ipamCh; render(); return; }
    const sh = e.target.closest('[data-ipam-shot]');
    if (sh) modal({ title: `${sh.dataset.ipamShot} ${IPAM_CARDS[sh.dataset.ipamShot].title}: in the Portal`, icon: 'eye', ok: 'Close',
      body: ipamShots(sh.dataset.ipamShot).map(x => `<figure class="ipam-fig"><img class="ipam-shot-big" src="${esc(x.url)}" alt="">${x.note ? `<figcaption>${esc(x.note)}</figcaption>` : ''}</figure>`).join('') });
  });
  p.addEventListener('change', e => {
    const u = e.target.dataset?.ipamUi; if (!u) return;
    const ev = ipamEv(), set = new Set(ev?.attest?.ui_verified || []);
    e.target.checked ? set.add(u) : set.delete(u);
    wsApi('/uipam/attest', { method: 'POST', body: { run_id: ev.run.run_id, ui_verified: [...set], leases_confirmed: !!ev.attest?.leases_confirmed } })
      .then(async () => { await loadIpam(); render(); }).catch(err => { e.target.checked = !e.target.checked; toast(esc(err.message), 'bad'); });
  });
}

/* ------------------------------------------------------------------ refresh loop */
let timer = null;
async function refresh() {
  if (S.mode === 'portal' && S.install && !S.install.done) await pollInstall();
  // Re-read /api/health every 30 s, so an administrator code issued after the page loaded shows the
  // "Administrator" link without a reload (and a removed code hides it).
  if (S.mode === 'portal' && Date.now() - (S.healthAt || 0) > 30000) {
    S.healthAt = Date.now();
    try { const h = await api('/api/health'); const changed = h.admin_login !== S.health?.admin_login || h.admin !== S.health?.admin; S.health = h; if (changed) renderRailFoot(); } catch { /* keep the last health */ }
  }
  if (base()) {
    try { S.state = await wsApi('/state'); S.stateErr = null; }
    catch (e) { S.state = null; S.stateErr = e.message; }
  } else { S.state = null; }
  trackJob();
  // Inventory and run results matter only on the discovery / services / traffic steps.
  // Load the inventory once after the key is set so the step-6 tick is right on any step; then only where it is shown.
  const firstLoad = !S.insightsTried && S.state?.credentials?.infoblox_api_key_configured;
  if (['discovery', 'services', 'traffic'].includes(S.active) || S.insightsDue || firstLoad) { S.insightsDue = false; await loadInsights(); }
  if (S.health?.features?.uipam && (S.active === 'ipam' || S.ipamDue || S.ipam === undefined)) { S.ipamDue = false; await loadIpam(); }
  render();
}
function schedule(ms) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try { await refresh(); } catch { /* keep polling */ }
    const active = S.state?.job?.running || (S.install && !S.install.done) || S.reverifying;
    schedule(document.hidden ? 15000 : active ? 2000 : 6000);
  }, ms);
}

/* ------------------------------------------------------------------ boot */
function bindStatic() {
  document.addEventListener('click', e => {
    const g = e.target.closest('[data-goto]'); if (g) { e.preventDefault(); go(g.dataset.goto); return; }
    const o = e.target.closest('[data-open]'); if (o) { const w = S.workspaces.find(x => x.workspace === o.dataset.open); if (w?.status === 'running') selectWorkspace(o.dataset.open); else startInstall(o.dataset.open, w?.customer || '', w?.realm || ''); }
  });
  $('#installBtn').onclick = connectAccount;
  $('#wsName').addEventListener('input', () => renderInstall(derive()));
  $('#wsRefresh').onclick = async () => { await loadWorkspaces(); render(); };
  $('#openBtn').onclick = () => openWithCode($('#openName').value, $('#openCode').value);
  $('#validateBtn').onclick = validate;
  $('#apiKey').addEventListener('keydown', e => { if (e.key === 'Enter') validate(); });
  $('#eyeBtn').onclick = () => { const k = $('#apiKey'); k.type = k.type === 'password' ? 'text' : 'password'; };
  $('#cfgSave').onclick = () => saveConfig(collectConfig(), $('#cfgSave'));
  $('#cfgRevert').onclick = () => { S.cfgDirty = false; loadConfig(); };
  $('#statusRefresh').onclick = () => busy($('#statusRefresh'), 'Refreshing…', refresh);
  $('#statusCheckBtn').onclick = () => runAction('status').catch(e => reportError(e));
  $('#cleanupBtn').onclick = cleanup;
  $('#mapBtn').onclick = () => busy($('#mapBtn'), 'Starting…', () => runAction('map').catch(e => reportError(e, 'Mapping: ')));
  $('#svcApply').onclick = applyServices;
  $('#prepareBtn').onclick = () => busy($('#prepareBtn'), 'Starting…', () => runAction('prepare').catch(e => reportError(e, 'Prepare: ')));
  $('#discoverBtn').onclick = () => busy($('#discoverBtn'), 'Starting…', () => runAction('discover').catch(e => reportError(e, 'Discovery: ')));
  $('#tideBtn').onclick = () => busy($('#tideBtn'), 'Starting…', () => runAction('tide').catch(e => reportError(e, 'TIDE: ')));
  $('#dnsZoneOnly').onclick = useDemoZone;
  $('#leasesBtn').onclick = () => busy($('#leasesBtn'), 'Starting…', () => runAction('ipam', { operation: 'leases' }).catch(e => reportError(e, 'Leases: ')));
  $('#qRun').onclick = sendTestQuery;
  $('#devFilter').addEventListener('input', e => { S.devFilter = e.target.value.trim(); renderDiscovery(derive()); });
  $('#dnsRun').onclick = () => runTraffic('dns', $('#dnsRun'));
  $('#tdRun').onclick = () => runTraffic('td', $('#tdRun'));
  $('#dhcpRun').onclick = () => runTraffic('dhcp', $('#dhcpRun'));
  $('#fullRun').onclick = () => runTraffic('full', $('#fullRun'));
  $('#fullSkipDhcp').onchange = () => renderFullResult(derive());
  $('#stopBtn').onclick = e => { e.stopPropagation(); stopJob(); };
  $('#consoleHead').onclick = e => { if (!e.target.closest('button')) openConsole(); };
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#modal').classList.contains('open')) $('#mCancel').click(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) schedule(100); });
}
function renderRailFoot() {
  if (S.mode !== 'portal') return;
  const h = S.health || {};
  const who = h.auth === 'verified-access'
    ? `Signed in as <b>${esc(h.user || 'unknown')}</b> through Infoblox SSO (AWS Verified Access). You see only your own workspaces.`
    : 'Workspace manager mode. Each SE workspace is an isolated container, reached only through <b>localhost</b>.';
  const adm = h.admin
    ? `<div class="admin-tag">${ico('key', 13)}<span>Administrator view${h.admin_login === 'code' ? ' · <a href="#" id="adminOut">Leave</a>' : ''}</span></div>`
    : h.admin_login === 'code' ? '<a href="#" id="adminIn" class="admin-link">Administrator</a>' : '';
  $('#railFoot').innerHTML = who + adm;
  $('#adminIn')?.addEventListener('click', e => { e.preventDefault(); adminSignIn(); });
  $('#adminOut')?.addEventListener('click', e => { e.preventDefault(); adminCode.set(null); adminChanged().then(() => toast('Administrator view off.')); });
}
async function adminChanged() {
  try { S.health = await api('/api/health'); } catch { /* keep the last health */ }
  renderRailFoot(); await loadConfig(); render();
}
async function adminSignIn() {
  const ok = await modal({ title: 'Administrator view', icon: 'key', ok: 'Switch to administrator view',
    body: '<p>For the controller administrator. Shows every readiness check and lets you change administrator-managed parameters (AWS, VPN and DHCP). It does not open other SEs\' workspaces.</p>'
      + '<label class="field"><span>Administrator code</span><input type="password" id="adminCodeIn" autocomplete="off" spellcheck="false"></label>'
      + '<p class="small faint">Issued on the controller with <code>demo-workspace admin-code</code>. Kept for this browser tab only.</p>' });
  const v = ($('#adminCodeIn')?.value || '').trim();
  if (!ok || !v) return;
  adminCode.set(v);
  await adminChanged();
  if (S.health?.admin) toast('Administrator view on for this browser tab.');
  else { adminCode.set(null); renderRailFoot(); toast('Administrator code not accepted.', 'bad'); }
}
async function boot() {
  hydrateIcons(); buildRail(); bindStatic(); bindIpam(); buildTraffic();
  try { S.health = await api('/api/health'); }
  catch { render(); toast('Cannot reach the demo backend. Is the server running and the SSM port forward open?', 'bad'); schedule(5000); return; }
  S.mode = S.health.mode === 'workspace-manager' ? 'portal' : 'direct';
  STEPS = stepsFor(S.health); buildRail();
  $('#p-ipam')?.classList.toggle('hidden', !S.health.features?.uipam);
  if (S.mode === 'portal') {
    await loadWorkspaces();
    const saved = store.get('ib.ws');
    if (saved && S.workspaces.some(w => w.workspace === saved)) S.ws = saved;
    if (adminCode.get() && !S.health.admin) adminCode.set(null);   // rotated or removed since this tab stored it
    renderRailFoot();
  }
  await refresh();
  await loadConfig();
  const hash = location.hash.replace('#', '');
  go(STEPS.some(s => s.id === hash) ? hash : recommendedStep(derive()), { quiet: true });
  schedule(2000);
}
boot();
