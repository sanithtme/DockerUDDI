# ECS end-to-end runbook: set up, switch one workspace, test, roll back

For the controller administrator. Every command is written out. Blocks are marked:

- **[W]** Windows PowerShell on the administrator workstation, with the AWS SSO profile.
- **[C]** Controller shell via SSM (`ssm-user`, or `demo-admin` once the service-account setup is applied).
- **(changes AWS)** Creates, changes or bills AWS resources. Run only with approval.

Nothing here deletes existing resources. Docker workspaces keep running until you move them. Tested offline only
(fake ECS API); this runbook is the first live run.

Variables are filled in as you go; keep both shells open. Region: `eu-north-1`.

## Before you start: checklist

Plan about 2 hours: about 45 minutes of AWS setup (steps 1 to 7), then 15 to 25 minutes for the deployment in step 9,
then traffic checks.

| # | Prerequisite | How to check |
|---|---|---|
| 1 | Approval for the AWS changes: CloudFormation stack (ECR, ECS cluster, 2 IAM roles, 1 security group, log group), IAM policy attachments on the controller role, and (if step 1b shows `igw-`) a subnet, route table, Elastic IP and NAT gateway (about USD 35 a month plus data). | Written approval from the account owner |
| 2 | Approval for the Infoblox side: each new deployment creates a billed NIOS-XaaS service and 2 AWS VPNs. Cleanup stays disabled. | Approval from the tenant owner |
| 3 | Your SSO role can create CloudFormation stacks with IAM resources, attach IAM policies, create EC2 subnets/NAT/EIP, and use ECR, ECS and CloudWatch Logs. | `aws sts get-caller-identity`; the test SSO role was AWSAdministratorAccess |
| 4 | The controller has enough network interfaces: each workspace task uses one ENI and the controller uses one. | Step 1a; a t3.medium gives 2 workspaces, a t3.large 2, an m5.xlarge 3 |
| 5 | The controller has memory: 512 MiB reserved per task. | `free -m` in step 0 |
| 6 | Quotas: 2 free VPN connections on the shared VGW per new deployment (limit 10), 1 Elastic IP and 1 NAT gateway if step 2 runs. | Step 2 of the Demo Center shows the VGW card |
| 7 | The controller and Windows checkouts are on the same pushed commit, and the Docker image builds on the controller. | `git log --oneline -1` on both; step 5 |
| 8 | An Infoblox API key for the realm (EU here) for each SE. Keys are held in memory only. | Step 1 of the Demo Center validates it |
| 9 | SEs reach the portal through the SSM port forward (`InfobloxDemoCenter-PortForward`, or `AWS-StartPortForwardingSession` for administrators). | Step 9 below |
| 10 | Decide what happens to existing Docker workspaces: keep them on Docker (default) or move them in step 10. | `docker ps --format '{{.Names}}' \| grep infoblox-demo-` |

What still applies on ECS:

- **API key after a restart:** a task that restarts (new image, stop, controller reboot) forgets the API key. The
  hourly default schedule then waits with "Enter and validate the Infoblox API key first" until the SE opens the
  workspace and enters the key again.
- **Not production-validated:** the ECS code was tested with a fake ECS API only. This runbook is its first live run.
  Treat the first workspace as a pilot and keep the Docker rollback (step 11) ready.

## 0. Prerequisites

**[W]**

```powershell
aws sso login --profile infoblox-sales
$env:AWS_PROFILE = "infoblox-sales"; $env:AWS_DEFAULT_REGION = "eu-north-1"
aws sts get-caller-identity
cd "C:\Users\svasanthakumar\OneDrive - Infoblox Inc\UDDI\dockeruddi"
git pull --ff-only; git log --oneline -1
$IID = "i-04f257994dfb8bbd5"          # controller; check it with the next command
aws ec2 describe-instances --instance-ids $IID --query "Reservations[0].Instances[0].[InstanceId,InstanceType,Placement.AvailabilityZone,SubnetId,VpcId,SecurityGroups[0].GroupId,IamInstanceProfile.Arn]" --output text
aws ssm start-session --target $IID
```

**[C]** (in the SSM session)

```bash
cd /home/ssm-user/uddi-xaas/DockerUDDI      # check: git rev-parse --show-toplevel
git pull --ff-only && git log --oneline -1  # must be the same commit as on Windows
~/.venvs/uddi-demo/bin/python -m pip install -q -e .
T=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 900')
md(){ curl -s -H "X-aws-ec2-metadata-token: $T" "http://169.254.169.254/latest/meta-data/$1"; }
MAC=$(md mac)
echo "IID=$(md instance-id) TYPE=$(md instance-type) AZ=$(md placement/availability-zone)"
echo "SUBNET=$(md network/interfaces/macs/$MAC/subnet-id) VPC=$(md network/interfaces/macs/$MAC/vpc-id)"
echo "CTRL_SG=$(md network/interfaces/macs/$MAC/security-group-ids | head -1) ROLE=$(md iam/security-credentials/)"
PU=$(systemctl show -p User --value infoblox-demo-portal); echo "PORTAL_USER=$PU UIDGID=$(id -u $PU):$(id -g $PU)"
free -m | head -2      # each workspace task reserves 512 MiB
```

Copy the printed values into the Windows shell:

**[W]**

```powershell
$TYPE = "<TYPE>"; $AZ = "<AZ>"; $SUBNET = "<SUBNET>"; $VPC = "<VPC>"; $CTRL_SG = "<CTRL_SG>"; $ROLE = "<ROLE>"; $UIDGID = "<UIDGID>"
$ACCOUNT = aws sts get-caller-identity --query Account --output text
$VGW = aws ec2 describe-vpn-gateways --filters "Name=attachment.vpc-id,Values=$VPC" "Name=state,Values=available" --query "VpnGateways[0].VpnGatewayId" --output text
$VGW
```

## 1. Read-only checks

**[W]**

```powershell
# a) How many tasks fit: each task takes one network interface (ENI); the controller already uses one.
aws ec2 describe-instance-types --instance-types $TYPE --query "InstanceTypes[0].NetworkInfo.MaximumNetworkInterfaces"

# b) How the shared subnet reaches the internet (explicit association first, else the VPC main route table).
aws ec2 describe-route-tables --filters "Name=association.subnet-id,Values=$SUBNET" --query "RouteTables[].Routes[?DestinationCidrBlock=='0.0.0.0/0'].[GatewayId,NatGatewayId]" --output text
aws ec2 describe-route-tables --filters "Name=vpc-id,Values=$VPC" "Name=association.main,Values=true" --query "RouteTables[].Routes[?DestinationCidrBlock=='0.0.0.0/0'].[GatewayId,NatGatewayId]" --output text

# c) Free /24s in the VPC (for step 2, if needed).
aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC" --query "Subnets[].[SubnetId,CidrBlock,AvailabilityZone]" --output table

# d) What the controller role has today (decides the task role in step 3).
aws iam list-attached-role-policies --role-name $ROLE --output table
aws iam list-role-policies --role-name $ROLE
```

Read the results:

- **a)** Workspaces that fit = the number minus 1 (a t3.medium has 3, so 2). Too few: stop and pick a bigger instance type.
- **b)** The answer decides step 2:
  - `nat-...`: tasks can use the shared subnet. Skip step 2 and set `$TASK_SUBNET = $SUBNET`.
  - `igw-...`: tasks on the EC2 launch type get no public IP, so in this subnet they cannot reach the Infoblox Portal
    or the AWS APIs. Do step 2.

## 2. Task subnet with a NAT gateway (only if 1b showed igw-) (changes AWS)

This adds one subnet, one route table and one NAT gateway to the shared VPC. It does not change the shared subnet, its
route table or the VGW. The NAT gateway costs about USD 35 a month plus data processing; check current pricing.
The subnet must be in the controller's Availability Zone (`$AZ`), because the task ENIs attach to that instance.

**[W]**

```powershell
$TASK_CIDR = "10.10.2.0/24"     # unused /24 inside 10.10.0.0/16 (see 1c); not 10.10.1.0/24
$TASK_SUBNET = aws ec2 create-subnet --vpc-id $VPC --cidr-block $TASK_CIDR --availability-zone $AZ --tag-specifications "ResourceType=subnet,Tags=[{Key=Name,Value=Infoblox-Sales-Demo-Tasks},{Key=ManagedBy,Value=infoblox-demo-workspace-manager}]" --query Subnet.SubnetId --output text
$EIP = aws ec2 allocate-address --domain vpc --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Name,Value=Infoblox-Sales-Demo-Tasks-NAT},{Key=ManagedBy,Value=infoblox-demo-workspace-manager}]" --query AllocationId --output text
$NAT = aws ec2 create-nat-gateway --subnet-id $SUBNET --allocation-id $EIP --tag-specifications "ResourceType=natgateway,Tags=[{Key=Name,Value=Infoblox-Sales-Demo-Tasks-NAT},{Key=ManagedBy,Value=infoblox-demo-workspace-manager}]" --query NatGateway.NatGatewayId --output text
aws ec2 wait nat-gateway-available --nat-gateway-ids $NAT
$TASK_RT = aws ec2 create-route-table --vpc-id $VPC --tag-specifications "ResourceType=route-table,Tags=[{Key=Name,Value=Infoblox-Sales-Demo-Tasks},{Key=ManagedBy,Value=infoblox-demo-workspace-manager}]" --query RouteTable.RouteTableId --output text
aws ec2 create-route --route-table-id $TASK_RT --destination-cidr-block 0.0.0.0/0 --nat-gateway-id $NAT
aws ec2 associate-route-table --route-table-id $TASK_RT --subnet-id $TASK_SUBNET
aws ec2 enable-vgw-route-propagation --route-table-id $TASK_RT --gateway-id $VGW   # NIOS-XaaS service routes via BGP
"TASK_SUBNET=$TASK_SUBNET TASK_RT=$TASK_RT NAT=$NAT EIP=$EIP"
```

The VGW advertises the whole VPC CIDR over BGP, so NIOS-XaaS can answer tasks in this subnet without any CSP change.

## 3. IAM (changes AWS, IAM)

**[W]**

```powershell
# ECS needs its service-linked role to attach task ENIs. "has been taken" means it already exists: fine.
aws iam create-service-linked-role --aws-service-name ecs.amazonaws.com

# The ECS agent on the controller registers with the cluster and pulls images with the instance role.
aws iam attach-role-policy --role-name $ROLE --policy-arn arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role
```

Task role (decision 2). Workspaces now call AWS with this role, not the controller role.

- **Option A**, today's permissions:
  - If 1d listed managed policies, set `$TASK_POLICY` to their ARNs, comma-separated.
  - If the controller relies on inline policies, create a managed copy from the reviewed example:

    ```powershell
    $TASK_POLICY = aws iam create-policy --policy-name InfobloxDemoWorkspaceTask --policy-document file://docs/iam/controller-role-policy.example.json --query Policy.Arn --output text
    ```

  Review the example first: it is an example, not proof of what the controller has.
- **Option B**, tag-scoped (recommended later): no policy is written yet. Use Option A for this test.

## 4. CloudFormation stack (changes AWS, IAM)

Creates the ECR repository, cluster, base task definition, execution and task roles, task security group, log group and
the Workspace Manager policy. The image tag is fixed now and pushed in step 5 (the repository refuses re-pushing a tag).

**[W]**

```powershell
$TAG = "1.3.0-$(git rev-parse --short HEAD)"
$REPO = "$ACCOUNT.dkr.ecr.eu-north-1.amazonaws.com/infoblox-nios-xaas-demo"
aws cloudformation deploy --stack-name infoblox-demo-ecs --template-file deploy/ecs/infoblox-demo-ecs.yaml --capabilities CAPABILITY_IAM --parameter-overrides "VpcId=$VPC" "ControllerSecurityGroupId=$CTRL_SG" "ImageUri=${REPO}:${TAG}" "WorkspaceUser=$UIDGID" "WorkspaceTaskPolicyArns=$TASK_POLICY"
aws cloudformation describe-stacks --stack-name infoblox-demo-ecs --query "Stacks[0].Outputs" --output table
$MGR_POLICY = aws cloudformation describe-stacks --stack-name infoblox-demo-ecs --query "Stacks[0].Outputs[?OutputKey=='WorkspaceManagerPolicyArn'].OutputValue" --output text
$TASK_SG = aws cloudformation describe-stack-resource --stack-name infoblox-demo-ecs --logical-resource-id TaskSecurityGroup --query StackResourceDetail.PhysicalResourceId --output text

# Let the Workspace Manager run and stop workspace tasks (scoped to this cluster and the two roles).
aws iam attach-role-policy --role-name $ROLE --policy-arn $MGR_POLICY
# Temporary: lets the controller push the image in step 5. Detached again right after.
aws iam attach-role-policy --role-name $ROLE --policy-arn arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser
"TAG=$TAG TASK_SG=$TASK_SG TASK_SUBNET=$TASK_SUBNET"
```

## 5. Build and push the image (changes AWS)

**[C]** (same commit as Windows, so the tag matches)

```bash
cd /home/ssm-user/uddi-xaas/DockerUDDI
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
TAG=1.3.0-$(git rev-parse --short HEAD); REPO=$ACCOUNT.dkr.ecr.eu-north-1.amazonaws.com/infoblox-nios-xaas-demo
aws ecr get-login-password --region eu-north-1 | docker login --username AWS --password-stdin "${REPO%%/*}"
docker build -t "$REPO:$TAG" . && docker push "$REPO:$TAG"
aws ecr describe-images --region eu-north-1 --repository-name infoblox-nios-xaas-demo --image-ids imageTag=$TAG --query 'imageDetails[0].[imageDigest,imageScanStatus.status]' --output text
docker logout "${REPO%%/*}"
```

**[W]**

```powershell
aws iam detach-role-policy --role-name $ROLE --policy-arn arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser
aws ecr describe-image-scan-findings --repository-name infoblox-nios-xaas-demo --image-id imageTag=$TAG --query "imageScanFindings.findingSeverityCounts"
```

## 6. Register the controller with the cluster (changes the controller)

Docker keeps running; the ECS agent uses the same daemon. Existing containers are not touched.

**[C]**

```bash
sudo dnf install -y ecs-init
sudo mkdir -p /etc/ecs
printf 'ECS_CLUSTER=infoblox-demo\nECS_ENABLE_TASK_IAM_ROLE=true\nECS_AWSVPC_BLOCK_IMDS=true\n' | sudo tee /etc/ecs/ecs.config
sudo systemctl enable --now ecs
sleep 30; curl -s http://localhost:51678/v1/metadata; echo
docker ps --format '{{.Names}}' | grep -E 'ecs-agent|infoblox-demo-'
```

**[W]**

```powershell
$CI = aws ecs list-container-instances --cluster infoblox-demo --query "containerInstanceArns[0]" --output text
aws ecs describe-container-instances --cluster infoblox-demo --container-instances $CI --query "containerInstances[0].[ec2InstanceId,agentConnected,status]" --output text
```

Expect the controller's instance ID, `True`, `ACTIVE`.

## 7. Switch the portal to ECS

**[C]** (put in the values from step 4)

```bash
sudo mkdir -p /etc/infoblox-demo
[ -f /etc/infoblox-demo/portal.env ] && sudo cp /etc/infoblox-demo/portal.env /etc/infoblox-demo/portal.env.bak-$(date +%F)
sudo tee -a /etc/infoblox-demo/portal.env >/dev/null <<'EOF'
INFOBLOX_DEMO_RUNTIME_BACKEND=ecs
INFOBLOX_DEMO_ECS_CLUSTER=infoblox-demo
INFOBLOX_DEMO_ECS_TASK_DEFINITION=infoblox-demo-workspace
INFOBLOX_DEMO_ECS_REGION=eu-north-1
INFOBLOX_DEMO_ECS_SECURITY_GROUPS=<TASK_SG>
INFOBLOX_DEMO_ECS_SUBNETS=<TASK_SUBNET>
EOF
sudo systemctl restart infoblox-demo-portal
systemctl is-active infoblox-demo-portal && journalctl -u infoblox-demo-portal -n 20 --no-pager
```

## 8. Smoke test: one new workspace as a task

**[C]**

```bash
set -a; . /etc/infoblox-demo/portal.env; set +a
~/.venvs/uddi-demo/bin/demo-workspace create ecs-e2e-1 --realm eu    # prints the access code once: keep it
~/.venvs/uddi-demo/bin/demo-workspace status ecs-e2e-1               # expect "status": "running"
aws ecs list-tasks --region eu-north-1 --cluster infoblox-demo
```

**[W]**

```powershell
$TASK = aws ecs list-tasks --cluster infoblox-demo --query "taskArns[0]" --output text
aws ecs describe-tasks --cluster infoblox-demo --tasks $TASK --include TAGS --query "tasks[0].[lastStatus,taskDefinitionArn,attachments[0].details[?name=='privateIPv4Address'].value|[0],tags]" --output json
aws logs tail /infoblox-demo/workspaces --since 15m
```

Expect `RUNNING`, a task definition ending in `infoblox-demo-workspace-ecs-e2e-1:1`, a private IP in the task subnet, and
the tag `Workspace=ecs-e2e-1`. The log shows the workspace API starting on port 8787.

If the task stops instead:

```powershell
aws ecs list-tasks --cluster infoblox-demo --desired-status STOPPED --query "taskArns[0]" --output text
aws ecs describe-tasks --cluster infoblox-demo --tasks <arn> --query "tasks[0].[stoppedReason,containers[0].reason]"
```

- **CannotPullContainerError:** image or tag.
- **ResourceInitializationError:** ENI or subnet.
- **RESOURCE:ENI** on RunTask: no free network interface.

## 9. End-to-end through the Demo Center

**[W]** (a second PowerShell window; keep it open)

```powershell
aws ssm start-session --profile infoblox-sales --region eu-north-1 --target $IID --document-name AWS-StartPortForwardingSession --parameters "portNumber=8787,localPortNumber=8787"
```

Open `http://localhost:8787`. Each step and what to expect:

| Step | Do | Expect |
|---|---|---|
| 1 | Open workspace `ecs-e2e-1` with its access code, or "Connect account" with the API key and realm EU (new workspace) | A new workspace shows the ECS install steps: cluster, directory, task definition, task, health, config.yaml |
| 2 | Access & services runs by itself; check the services; Save and continue | The deployment checks are green. "Traffic path from this controller" is UNVERIFIED (tasks cannot read instance metadata; expected) |
| 3 | Deploy new **(changes AWS and Infoblox: a NIOS-XaaS service and 2 VPNs, billed; 15-25 min)** | Ends in DEMO READY |
| 4 | Deployment status | BGP UP on both tunnels; DHCP scope = the task subnet, relay = the task IP; lifetime 30 days |
| 5 | DHCP tab: 1 client, Request; then a DNS test query; then Full demo as a dry run, then for real | DHCP: ACK and a lease. DNS: answered. Full demo: every stage done or skipped with a reason |

**[W]** read-only checks while it runs:

```powershell
$DEP = "<deployment id from step 4>"
aws ec2 describe-vpn-connections --filters "Name=tag:DeploymentId,Values=$DEP" --query "VpnConnections[].{VPN:VpnConnectionId,Tunnels:VgwTelemetry[].{IP:OutsideIpAddress,Status:Status,Routes:AcceptedRouteCount}}" --output json
aws ec2 describe-route-tables --route-table-ids $TASK_RT --query "RouteTables[0].Routes[?Origin=='EnableVgwRoutePropagation'].[DestinationCidrBlock,State]" --output text
aws logs tail /infoblox-demo/workspaces --since 10m --filter-pattern "DORA"
```

In the Infoblox Portal: the DHCP lease for the synthetic client, and the DNS activity. Note whether DNS shows under the
devices or under the task IP. That answers the EDNS attribution question.

## 10. Move an existing Docker workspace (optional)

**[C]**

```bash
docker ps --format '{{.Names}}' | grep infoblox-demo-
docker stop infoblox-demo-<name>
~/.venvs/uddi-demo/bin/demo-workspace start <name>
~/.venvs/uddi-demo/bin/demo-workspace status <name>
```

It keeps its config, deployment record and PSKs (same workspace directory).

Its next DHCP run uses the task IP as relay, so the scope follows that subnet. Its existing DHCP host stays tied to the
first IP space.

## 11. Roll back (no deletion)

**[C]**

```bash
sudo sed -i '/^INFOBLOX_DEMO_RUNTIME_BACKEND=ecs$/d' /etc/infoblox-demo/portal.env
sudo systemctl restart infoblox-demo-portal
```

**[W]**

```powershell
aws ecs list-tasks --cluster infoblox-demo --query "taskArns" --output text
aws ecs stop-task --cluster infoblox-demo --task <arn> --reason "rollback to Docker"
```

**[C]**

```bash
docker start infoblox-demo-<name>     # for each workspace that was moved
```

## 12. Remove the ECS setup later (deletes resources: only after an explicit decision)

Demo deployments made during the test are not removed by this: cleanup stays disabled, so their VPNs and NIOS-XaaS
service need the administrator's reviewed cleanup. Remove the ECS setup only once no workspace runs as a task.

**[C]**

```bash
sudo systemctl disable --now ecs
```

**[W]**

```powershell
aws ecs list-task-definitions --family-prefix infoblox-demo-workspace- --query "taskDefinitionArns" --output text    # deregister each with: aws ecs deregister-task-definition --task-definition <arn>
aws ecs deregister-container-instance --cluster infoblox-demo --container-instance $CI --force
aws ecr batch-delete-image --repository-name infoblox-nios-xaas-demo --image-ids imageTag=$TAG
aws iam detach-role-policy --role-name $ROLE --policy-arn $MGR_POLICY
aws cloudformation delete-stack --stack-name infoblox-demo-ecs; aws cloudformation wait stack-delete-complete --stack-name infoblox-demo-ecs
aws iam detach-role-policy --role-name $ROLE --policy-arn arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role
# Only if step 2 was done:
aws ec2 delete-nat-gateway --nat-gateway-id $NAT; aws ec2 wait nat-gateway-deleted --nat-gateway-ids $NAT
aws ec2 release-address --allocation-id $EIP
aws ec2 disassociate-route-table --association-id (aws ec2 describe-route-tables --route-table-ids $TASK_RT --query "RouteTables[0].Associations[0].RouteTableAssociationId" --output text)
aws ec2 delete-route-table --route-table-id $TASK_RT
aws ec2 delete-subnet --subnet-id $TASK_SUBNET
```

## Known limits during this test

- **One container instance.** Host volumes tie tasks to the controller, so run only one container instance.
- **Spoof DNS from a task:** dropped while the task ENI's source/destination check is on. `edns` (the default) is
  unaffected.
- **Cleanup** stays disabled.
- **Expiry report:** still the systemd timer on the controller.
- **Code:** first live run of the ECS code. Report anything that differs from the "Expect" lines above.
