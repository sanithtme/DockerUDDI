# uIPAM demo: results

> RECONSTRUCTED FIXTURE. This file was rebuilt from the operator's description of the latest run (24 of 27, the reserved attempt refused with HTTP 400, the association answered with HTTP 202, next-available answered 'body is not allowed', the 10.210.0.0/16 federated block refused, no DHCP host, zero leases). It is NOT the real report. Replace it with your own demo_report.md.

24 of 27 steps matched the expectation.

<!-- facts: {"dhcp_host": null, "leases": 0} -->

| Use case | Step | Expected | Actual | HTTP | Basis | Match | Message |
|---|---|---|---|---|---|---|---|
| U1 | West creates 10.10.1.0/24 | ok | ok | 200 | tested | yes |  |
| U1 | East creates 10.10.2.0/24 | ok | ok | 200 | tested | yes |  |
| U2 | East (different IP space, SAME realm) creates 10.10.1.0/24 | refused | refused | 400 | tested | yes | CIDR range '10.10.1.0/24' conflicts with existing block `delegation`, '10.10.1.0/24'. |
| U2 | Lab (different IP space, NO realm) creates 10.10.1.0/24 | ok | ok | 200 | tested | yes |  |
| U2 | West creates 10.10.1.0/24 a second time (SAME IP space) | refused | refused | 400 | tested | yes | The ipam/subnet(10.10.1.0 - 10.10.1.255) cannot be inserted because it would be contained into ipam/subnet(10.10.1.0 - 10.10.1.255). |
| U3 | Declare overlapping block 192.168.0.0/16 in Corp | ok | ok | 200 | tested | yes |  |
| U3 | West creates 192.168.1.0/24 | ok | ok | 200 | tested | yes |  |
| U3 | East creates 192.168.1.0/24 (a copy) | ok | ok | 200 | tested | yes |  |
| U3 | West creates 10.10.5.0/24 | ok | ok | 200 | tested | yes |  |
| U3 | Declare an overlapping block on 10.10.5.0/24 afterwards | refused | refused | 400 | tested | yes | CIDR range '10.10.5.0/24' conflicts with existing block `delegation`, '10.10.5.0/24'. |
| U4 | Declare reserved block 10.250.0.0/16 in Corp | ok | ok | 200 | tested | yes |  |
| U4 | West creates 10.250.1.0/24 inside it | refused | refused | 400 | untested | yes | (message not captured in this reconstruction) |
| U5 | Next available /24 under 10.210.0.0/16 with NO federated block | refused | refused | 400 | tested | yes | body is not allowed |
| U5 | Declare federated block 10.210.0.0/16 in Corp (equal to the parent) | ok | refused | 400 | tested | NO | The exact prefix already has a delegation (reconstructed wording). |
| U5 | Next available /24, now with the federated block | ok | refused | 400 | tested | NO | body is not allowed |
| U5 | And once more: the next free /24 | ok | refused | 400 | documented | NO | body is not allowed |
| U6 | West (Corp) creates 198.51.100.0/26 | ok | ok | 200 | tested | yes |  |
| U6 | Plant (Acq, a different realm) creates the same 198.51.100.0/26 | ok | ok | 200 | untested | yes |  |
| U6 | Corp reserves 203.0.113.192/26 | ok | ok | 200 | tested | yes |  |
| U6 | Acq declares the same 203.0.113.192/26 as OVERLAPPING | ok | ok | 200 | untested | yes |  |
| U7 | Declare federated block 203.0.113.0/25 in Corp as the planning range | ok | ok | 200 | documented | yes |  |
| U7 | Associate DEMO-Plant with the Corp realm | ok | ok | 202 | untested | yes |  |
| U7 | Plant creates the replacement 203.0.113.64/26 | ok | ok | 200 | untested | yes |  |
| U8 | West creates 10.10.8.0/24 (no DHCP host, so no leases) | ok | ok | 200 | tested | yes |  |
| U8 | Create DHCP range 10.10.8.100 to 10.10.8.200 | ok | ok | 200 | untested | yes |  |
| U8 | Create fixed address 10.10.8.10 | ok | ok | 200 | untested | yes |  |
| U8 | Create reservation 10.10.8.20 | ok | ok | 200 | untested | yes |  |

Rows marked NO are findings. Do not edit the expectation to make them match.
