from __future__ import annotations
import argparse, json, subprocess
from demo_workspace import create, get_record, sanitize, start, stop, container_status, list_records, issue_code, public
from demo_realm import REALMS


def main():
    p=argparse.ArgumentParser(prog='demo-workspace',description='Admin/debug workspace launcher. SEs normally use the browser UI.')
    s=p.add_subparsers(dest='cmd',required=True)
    c=s.add_parser('create'); c.add_argument('se_name'); c.add_argument('--customer',default='')
    c.add_argument('--realm',choices=sorted(REALMS),help='Infoblox Portal realm (required for a new workspace)')
    for n in ('status','stop','start'): q=s.add_parser(n); q.add_argument('se_name')
    s.add_parser('list')
    q=s.add_parser('issue-code',help='issue or rotate a workspace access code (prints it once)'); q.add_argument('se_name')
    q=s.add_parser('clear-owner',help='remove the SSO owner of a workspace; the next user with its access code claims it'); q.add_argument('se_name')
    q=s.add_parser('admin-code',help='issue or rotate the Demo Center administrator code for localhost/SSM mode (prints it once)')
    q.add_argument('--remove',action='store_true',help='turn the administrator code off')
    a=p.parse_args()
    if a.cmd=='list': print(json.dumps(list_records(),indent=2)); return 0
    if a.cmd=='admin-code':
        import demo_workspace
        if a.remove:
            print('Administrator code removed.' if demo_workspace.remove_admin_code() else 'No administrator code was set.'); return 0
        code=demo_workspace.issue_admin_code()
        print(f'Administrator code (shown once; any earlier code stops working): {code}')
        print('In the Demo Center, select "Administrator" at the bottom of the left rail and enter it. It shows every readiness')
        print('check and lets you change administrator-managed parameters. It never opens another SE\'s workspace.')
        return 0
    name=sanitize(a.se_name)
    if a.cmd=='clear-owner':
        import demo_workspace
        demo_workspace.set_owner(name,None); print(f'SSO owner removed from {name}. Issue a new access code (demo-workspace issue-code {name}) for the new owner.'); return 0
    if a.cmd=='issue-code':
        print(f'Access code for {name} (shown once; give it to the SE who owns this workspace): {issue_code(name)}'); return 0
    if a.cmd=='create':
        new=get_record(name).get('code_hash') is None; r=create(name,a.customer,realm=a.realm); print(json.dumps(public(r),indent=2))
        if new: print(f'Access code (shown once): {issue_code(name)}')
        return 0
    if a.cmd=='status': r=get_record(name); s=container_status(r); r=public(r); r['status']=s; print(json.dumps(r,indent=2)); return 0
    r=start(name) if a.cmd=='start' else stop(name); print(json.dumps(public(r),indent=2))
    if r.get('recreated'): print(f"Recreated {r['container']} ({'; '.join(r['recreated'])}); files, config and deployment record are kept.")
    return 0

if __name__=='__main__': raise SystemExit(main())
