#!/usr/bin/env python3
"""Read-only runtime checks for Cloud5 TEST. Requires AWS CLI v2 and Python 3.10+."""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.error import URLError

ACCOUNT = '326553917564'
REGION = 'eu-west-1'
PREFIX = 'cloud5-infra-test'
BUCKET = f'{PREFIX}-storage-{ACCOUNT}'
TOPIC = f'arn:aws:sns:{REGION}:{ACCOUNT}:{PREFIX}-alerts'
TAGS = {'Owner': 'drghassen', 'Project': 'terraform-cloud-project', 'Environment': 'test', 'ManagedBy': 'Terraform'}
AZS = {'eu-west-1a', 'eu-west-1b'}
VALIDATION_ARN = f'arn:aws:sts::{ACCOUNT}:assumed-role/{PREFIX}-github-terraform-validation/terraform-test-validation'

class CheckError(Exception):
    pass

def require(condition, message):
    if not condition:
        raise CheckError(message)

def aws(service, operation, *args):
    try:
        p = subprocess.run(['aws', service, operation, *args, '--region', REGION,
                            '--output', 'json', '--no-cli-pager'], capture_output=True,
                           text=True, timeout=25, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f'{service}:{operation}: CLI unavailable or timed out') from exc
    if p.returncode:
        # Never put raw CLI diagnostics, policies or credentials into the report.
        raise CheckError(f'{service}:{operation}: AWS API failed; inspect authorized local diagnostics')
    try:
        return json.loads(p.stdout)
    except ValueError as exc:
        raise CheckError(f'{service}:{operation}: invalid JSON response') from exc

def one(items, label):
    require(len(items) == 1, f'{label}: expected exactly one resource')
    return items[0]

def owned(tags, label):
    keys = {t['Key']: t['Value'] for t in tags}
    require(all(keys.get(k) == v for k, v in TAGS.items()), f'{label}: ownership tags do not match TEST')

def s3(operation):
    return aws('s3api', operation, '--bucket', BUCKET, '--expected-bucket-owner', ACCOUNT)

def exact_ingress(group, source, port):
    perms = group.get('IpPermissions', [])
    require(len(perms) == 1, 'unexpected ingress rules')
    p = perms[0]
    require(p.get('IpProtocol') == 'tcp' and p.get('FromPort') == port and p.get('ToPort') == port,
            'unexpected ingress protocol or port')
    require(not any(p.get(k) for k in ('IpRanges', 'Ipv6Ranges', 'PrefixListIds')), 'unexpected CIDR or prefix-list ingress')
    require([g.get('GroupId') for g in p.get('UserIdGroupPairs', [])] == [source], 'unexpected ingress security group')

def exact_tcp_rules(permissions, expected):
    """Compare all TCP peer/port tuples, including unexpected IPv6 or prefix lists."""
    actual = []
    for rule in permissions:
        require(rule.get('IpProtocol') == 'tcp' and rule.get('FromPort') == rule.get('ToPort'),
                'unexpected security group protocol or port range')
        require(not rule.get('Ipv6Ranges') and not rule.get('PrefixListIds'),
                'unexpected IPv6 or prefix-list rule')
        port = rule.get('FromPort')
        peers = [('cidr', peer['CidrIp'], port) for peer in rule.get('IpRanges', [])]
        peers += [('sg', peer['GroupId'], port) for peer in rule.get('UserIdGroupPairs', [])]
        require(bool(peers), 'security group rule without peer')
        actual.extend(peers)
    require(sorted(actual) == sorted(expected), 'unexpected security group peer or port')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def http_check(dns):
    require(isinstance(dns, str) and re.fullmatch(
        rf'{re.escape(PREFIX)}-alb-[a-z0-9]+\.{re.escape(REGION)}\.elb\.amazonaws\.com', dns),
            'unexpected ALB DNS name')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(f'http://{dns}/', timeout=10) as response:
            require(response.status == 200, 'HTTP status is not 200')
            body = response.read(65536)
            require(b'<h1>Terraform Cloud Project</h1>' in body, 'unexpected page content')
    except (URLError, TimeoutError, OSError) as exc:
        raise CheckError('HTTP request failed') from exc

class Validator:
    def __init__(self, backup_days):
        self.backup_days = backup_days

    def alb(self):
        a = one(aws('elbv2', 'describe-load-balancers', '--names', PREFIX+'-alb')['LoadBalancers'], 'ALB')
        require(a['LoadBalancerName'] == PREFIX+'-alb' and a['Scheme'] == 'internet-facing' and a['Type'] == 'application', 'unexpected ALB configuration')
        require(a['State']['Code'] == 'active', 'ALB not active')
        require({z['ZoneName'] for z in a['AvailabilityZones']} == AZS, 'ALB AZ mismatch')
        owned(one(aws('elbv2','describe-tags','--resource-arns',a['LoadBalancerArn'])['TagDescriptions'], 'ALB tags')['Tags'], 'ALB')
        return a

    def target_group(self, alb):
        t = one(aws('elbv2','describe-target-groups','--names',PREFIX+'-web-tg')['TargetGroups'], 'target group')
        require(t['VpcId'] == alb['VpcId'] and t['LoadBalancerArns'] == [alb['LoadBalancerArn']], 'target group not attached to TEST ALB')
        require(t['TargetType'] == 'instance' and t['Protocol'] == 'HTTP' and t['Port'] == 80 and t['HealthCheckPath'] == '/' and t['Matcher']['HttpCode'] == '200', 'target group settings mismatch')
        owned(one(aws('elbv2','describe-tags','--resource-arns',t['TargetGroupArn'])['TagDescriptions'], 'target tags')['Tags'], 'target group')
        return t

    def http(self):
        http_check(self.alb()['DNSName'])

    def load_balancer(self):
        a = self.alb()
        t = self.target_group(a)
        listeners = aws('elbv2','describe-listeners','--load-balancer-arn',a['LoadBalancerArn'])['Listeners']
        listener = one(listeners, 'HTTP listener')
        require(listener['Protocol'] == 'HTTP' and listener['Port'] == 80, 'unexpected listener')
        actions = listener['DefaultActions']
        action = one(actions, 'listener action')
        require(action['Type'] == 'forward', 'listener does not forward')
        targets = [x['TargetGroupArn'] for x in action.get('ForwardConfig', {}).get('TargetGroups', [])] or [action.get('TargetGroupArn')]
        require(targets == [t['TargetGroupArn']], 'listener target mismatch')

    def asg(self):
        g = one(aws('autoscaling','describe-auto-scaling-groups','--auto-scaling-group-names',PREFIX+'-web-asg')['AutoScalingGroups'], 'ASG')
        owned(g['Tags'], 'ASG')
        require(g['MinSize'] == 2 and g['MaxSize'] == 4 and 2 <= g['DesiredCapacity'] <= 4, 'ASG capacity settings mismatch')
        require(g['HealthCheckType'] == 'ELB', 'ASG not using ELB health checks')
        members = g['Instances']
        require(len(members) == g['DesiredCapacity'] and all(i['LifecycleState'] == 'InService' and i['HealthStatus'] == 'Healthy' for i in members), 'ASG not at healthy desired capacity')
        require({i['AvailabilityZone'] for i in members} == AZS, 'ASG not distributed across both AZs')
        return g

    def targets(self):
        g = self.asg()
        t = self.target_group(self.alb())
        require(g['TargetGroupARNs'] == [t['TargetGroupArn']], 'ASG target group mismatch')
        health = aws('elbv2','describe-target-health','--target-group-arn',t['TargetGroupArn'])['TargetHealthDescriptions']
        require(len(health) == g['DesiredCapacity'] and all(x['TargetHealth']['State'] == 'healthy' and x['Target']['Port'] == 80 for x in health), 'targets not all healthy')
        require({x['Target']['Id'] for x in health} == {x['InstanceId'] for x in g['Instances']}, 'target membership differs from ASG')

    def group(self, name, vpc):
        g = one(aws('ec2','describe-security-groups','--filters',f'Name=vpc-id,Values={vpc}',f'Name=group-name,Values={name}')['SecurityGroups'], name)
        owned(g['Tags'], name)
        return g

    def instances(self):
        g = self.asg()
        a = self.alb()
        web = self.group(PREFIX+'-web-sg', a['VpcId'])
        ids = [x['InstanceId'] for x in g['Instances']]
        rs = aws('ec2','describe-instances','--instance-ids',*ids)['Reservations']
        instances = [i for r in rs for i in r['Instances']]
        require({i['InstanceId'] for i in instances} == set(ids), 'EC2 membership mismatch')
        for i in instances:
            owned(i['Tags'], 'EC2')
            require(i['State']['Name'] == 'running' and i['VpcId'] == a['VpcId'] and not i.get('PublicIpAddress'), 'EC2 is not running/private in TEST VPC')
            require(i['MetadataOptions']['HttpTokens'] == 'required', 'IMDSv2 not required')
            require({s['GroupId'] for s in i['SecurityGroups']} == {web['GroupId']}, 'unexpected EC2 security group')
            require(not any(n.get('Association', {}).get('PublicIp') for n in i.get('NetworkInterfaces', [])), 'EC2 interface has public IP')
        status = aws('ec2','describe-instance-status','--instance-ids',*ids,'--include-all-instances')['InstanceStatuses']
        require({s['InstanceId'] for s in status} == set(ids) and all(s['InstanceStatus']['Status'] == 'ok' and s['SystemStatus']['Status'] == 'ok' for s in status), 'EC2 status checks not OK')
        require({i['Placement']['AvailabilityZone'] for i in instances} == AZS, 'EC2 AZ mismatch')
        subnets = aws('ec2','describe-subnets','--subnet-ids',*sorted({i['SubnetId'] for i in instances}))['Subnets']
        for s in subnets:
            owned(s['Tags'], 'application subnet')
            require(s['VpcId'] == a['VpcId'] and not s['MapPublicIpOnLaunch'] and any(t['Key']=='Tier' and t['Value']=='private-app' for t in s['Tags']), 'application subnet is not private by configuration')

    def database(self):
        a = self.alb()
        d = one(aws('rds','describe-db-instances','--db-instance-identifier',PREFIX+'-postgres')['DBInstances'], 'RDS')
        require(d['DBInstanceStatus'] == 'available' and d['Engine'] == 'postgres' and not d['PubliclyAccessible'] and d['StorageEncrypted'], 'RDS availability/privacy/encryption failed')
        require(d['BackupRetentionPeriod'] == self.backup_days and d['Endpoint']['Port'] == 5432 and not d['MultiAZ'], 'RDS TEST configuration mismatch')
        require(d['DBSubnetGroup']['VpcId'] == a['VpcId'] and {s['SubnetAvailabilityZone']['Name'] for s in d['DBSubnetGroup']['Subnets']} == AZS, 'RDS subnet group mismatch')
        db = self.group(PREFIX+'-db-sg', a['VpcId'])
        require({s['VpcSecurityGroupId'] for s in d['VpcSecurityGroups']} == {db['GroupId']}, 'RDS security group mismatch')
        owned(aws('rds','list-tags-for-resource','--resource-name',d['DBInstanceArn'])['TagList'], 'RDS')

    def network(self):
        a = self.alb()
        web = self.group(PREFIX+'-web-sg', a['VpcId'])
        db = self.group(PREFIX+'-db-sg', a['VpcId'])
        alb = self.group(PREFIX+'-alb-sg', a['VpcId'])
        require(a['SecurityGroups'] == [alb['GroupId']], 'ALB security group mismatch')
        exact_ingress(web, alb['GroupId'], 80)
        exact_ingress(db, web['GroupId'], 5432)
        exact_tcp_rules(alb['IpPermissions'], [('cidr', '0.0.0.0/0', 80)])
        exact_tcp_rules(alb['IpPermissionsEgress'], [('sg', web['GroupId'], 80)])
        exact_tcp_rules(web['IpPermissionsEgress'], [('cidr', '0.0.0.0/0', 443), ('sg', db['GroupId'], 5432)])
        require(not db['IpPermissionsEgress'], 'RDS security group has unexpected egress')
        default = one(aws('ec2','describe-security-groups','--filters',f"Name=vpc-id,Values={a['VpcId']}",'Name=group-name,Values=default')['SecurityGroups'], 'default SG')
        require(not default['IpPermissions'] and not default['IpPermissionsEgress'], 'default SG not locked down')
        owned(default['Tags'], 'default SG')

    def topology(self):
        a = self.alb()
        vpc = a['VpcId']
        owned(one(aws('ec2','describe-vpcs','--vpc-ids',vpc)['Vpcs'], 'VPC')['Tags'], 'VPC')
        subnets = aws('ec2','describe-subnets','--filters',f'Name=vpc-id,Values={vpc}')['Subnets']
        require(len(subnets) == 6, 'expected six TEST subnets')
        tables = aws('ec2','describe-route-tables','--filters',f'Name=vpc-id,Values={vpc}')['RouteTables']
        nat = [n for n in aws('ec2','describe-nat-gateways','--filter',f'Name=vpc-id,Values={vpc}','Name=state,Values=available')['NatGateways']]
        require(len(nat) == 1, 'expected one available TEST NAT gateway')
        owned(nat[0]['Tags'], 'NAT gateway')
        igw = one(aws('ec2','describe-internet-gateways','--filters',f'Name=attachment.vpc-id,Values={vpc}')['InternetGateways'], 'IGW')
        owned(igw['Tags'], 'IGW')
        tiers = {k: [] for k in ('public','private-app','private-db')}
        for subnet in subnets:
            owned(subnet['Tags'], 'subnet')
            tier = {x['Key']:x['Value'] for x in subnet['Tags']}.get('Tier')
            require(tier in tiers and not subnet['MapPublicIpOnLaunch'], 'unexpected subnet configuration')
            tiers[tier].append(subnet)
            table = one([t for t in tables if any(x.get('SubnetId')==subnet['SubnetId'] for x in t['Associations'])], 'subnet route table')
            owned(table['Tags'], 'route table')
            routes = [r for r in table['Routes'] if r.get('GatewayId') != 'local']
            if tier == 'private-db':
                require(not routes, 'DB subnet has nonlocal route')
            else:
                route = one(routes, 'default route')
                require(route.get('DestinationCidrBlock')=='0.0.0.0/0' and route['State']=='active', 'default route inactive or unexpected')
                require(route.get('GatewayId')==igw['InternetGatewayId'] if tier=='public' else route.get('NatGatewayId')==nat[0]['NatGatewayId'], 'default route points to wrong gateway')
        for tier, entries in tiers.items():
            require(len(entries)==2 and {x['AvailabilityZone'] for x in entries}==AZS, 'subnet tier AZ mismatch')
        require({x['SubnetId'] for x in tiers['public']} == {z['SubnetId'] for z in a['AvailabilityZones']}, 'ALB subnet mismatch')
        require(nat[0]['SubnetId'] in {x['SubnetId'] for x in tiers['public']}, 'NAT is outside public subnets')

    def storage(self):
        owned(s3('get-bucket-tagging')['TagSet'], 'S3')
        p = s3('get-public-access-block')['PublicAccessBlockConfiguration']
        require(all(p.get(k) is True for k in ('BlockPublicAcls','IgnorePublicAcls','BlockPublicPolicy','RestrictPublicBuckets')), 'S3 public access block incomplete')
        require(s3('get-bucket-policy-status')['PolicyStatus']['IsPublic'] is False, 'S3 policy is public')
        require(one(s3('get-bucket-ownership-controls')['OwnershipControls']['Rules'], 'S3 ownership')['ObjectOwnership'] == 'BucketOwnerEnforced', 'S3 ownership mismatch')
        e = one(s3('get-bucket-encryption')['ServerSideEncryptionConfiguration']['Rules'], 'S3 encryption')
        require(e['ApplyServerSideEncryptionByDefault']['SSEAlgorithm'] == 'AES256', 'S3 encryption mismatch')
        policy = json.loads(s3('get-bucket-policy')['Policy'])
        expected = {'Version':'2012-10-17','Statement':[{'Sid':'DenyInsecureTransport','Effect':'Deny','Principal':'*','Action':'s3:*','Resource':[f'arn:aws:s3:::{BUCKET}',f'arn:aws:s3:::{BUCKET}/*'],'Condition':{'Bool':{'aws:SecureTransport':'false'}}}]}
        # Exact expected statement; resource array order is immaterial.
        st = one(policy['Statement'], 'bucket policy')
        st['Resource'] = sorted(st['Resource'])
        expected['Statement'][0]['Resource'].sort()
        require(policy == expected, 'S3 transport policy differs from Terraform')

    def lifecycle(self):
        require(s3('get-bucket-versioning').get('Status') == 'Enabled', 'S3 versioning disabled')
        r = one(s3('get-bucket-lifecycle-configuration')['Rules'], 'lifecycle rule')
        require(r['ID'] == 'expire-old-versions-and-incomplete-uploads' and r['Status'] == 'Enabled', 'lifecycle identity/status mismatch')
        require(r.get('Prefix','') == '' and r.get('Filter',{}) in ({},{'Prefix':''}), 'lifecycle filter restricts scope')
        require(r.get('NoncurrentVersionExpiration') == {'NoncurrentDays':90} and r.get('AbortIncompleteMultipartUpload') == {'DaysAfterInitiation':7}, 'lifecycle retention mismatch')
        require(not any(r.get(k) for k in ('Expiration','Transitions','NoncurrentVersionTransitions')), 'unexpected lifecycle action')

    def monitoring(self):
        dashboard = aws('cloudwatch','get-dashboard','--dashboard-name',PREFIX+'-operations')
        require(len(json.loads(dashboard['DashboardBody']).get('widgets', [])) == 9, 'dashboard widgets mismatch')
        alb = self.alb()['LoadBalancerArn'].split('loadbalancer/',1)[1]
        target = self.target_group(self.alb())['TargetGroupArn'].split(':',5)[5]
        spec = {
            'healthy-hosts-low':('AWS/ApplicationELB','HealthyHostCount',2,{'LoadBalancer':alb,'TargetGroup':target},'Minimum',60,'LessThanThreshold',3,2,'breaching'),
            'alb-5xx-high':('AWS/ApplicationELB','HTTPCode_ELB_5XX_Count',5,{'LoadBalancer':alb},'Sum',300,'GreaterThanOrEqualToThreshold',1,1,'notBreaching'),
            'ec2-cpu-high':('AWS/EC2','CPUUtilization',80,{'AutoScalingGroupName':PREFIX+'-web-asg'},'Average',300,'GreaterThanThreshold',2,2,'missing'),
            'rds-storage-low':('AWS/RDS','FreeStorageSpace',5*1024**3,{'DBInstanceIdentifier':PREFIX+'-postgres'},'Minimum',300,'LessThanThreshold',2,2,'missing')}
        names = [PREFIX+'-'+k for k in spec]
        alarms = aws('cloudwatch','describe-alarms','--alarm-names',*names)['MetricAlarms']
        require({a['AlarmName'] for a in alarms} == set(names), 'missing CloudWatch alarms')
        for a in alarms:
            actual = (a['Namespace'],a['MetricName'],a['Threshold'],{d['Name']:d['Value'] for d in a['Dimensions']},a['Statistic'],a['Period'],a['ComparisonOperator'],a['EvaluationPeriods'],a['DatapointsToAlarm'],a['TreatMissingData'])
            require(actual == spec[a['AlarmName'][len(PREFIX)+1:]] and a['ActionsEnabled'] and a['AlarmActions'] == [TOPIC] and a['OKActions'] == [TOPIC], 'CloudWatch alarm configuration mismatch')
            owned(aws('cloudwatch','list-tags-for-resource','--resource-arn',a['AlarmArn'])['Tags'], 'alarm')
        require(all(a['StateValue'] != 'ALARM' for a in alarms), 'one or more CloudWatch alarms in ALARM')
        # A fresh sample is stronger evidence than the mere existence of a metric.
        end = dt.datetime.now(dt.timezone.utc)
        start = end-dt.timedelta(minutes=15)
        for ns, metric, dims, stat, period in [
            ('AWS/ApplicationELB','HealthyHostCount',{'LoadBalancer':alb,'TargetGroup':target},'Minimum',60),
            ('AWS/AutoScaling','GroupInServiceInstances',{'AutoScalingGroupName':PREFIX+'-web-asg'},'Average',60),
            ('AWS/EC2','CPUUtilization',{'AutoScalingGroupName':PREFIX+'-web-asg'},'Average',300),
            ('AWS/RDS','FreeStorageSpace',{'DBInstanceIdentifier':PREFIX+'-postgres'},'Minimum',300)]:
            points = aws('cloudwatch','get-metric-statistics','--namespace',ns,'--metric-name',metric,'--dimensions',*[f'Name={k},Value={v}' for k,v in dims.items()],'--start-time',start.isoformat(),'--end-time',end.isoformat(),'--period',str(period),'--statistics',stat)['Datapoints']
            require(bool(points), f'no recent CloudWatch datapoints: {metric}')

    def sns(self):
        a = aws('sns','get-topic-attributes','--topic-arn',TOPIC)['Attributes']
        require(a['TopicArn'] == TOPIC and a.get('KmsMasterKeyId') == f'arn:aws:kms:{REGION}:{ACCOUNT}:key/8f053e2f-9f84-4d50-8bf9-59d9cd147a83', 'SNS topic/KMS mismatch')
        owned(aws('sns','list-tags-for-resource','--resource-arn',TOPIC)['Tags'], 'SNS')
        p = json.loads(a['Policy'])
        st = one([s for s in p['Statement'] if s.get('Sid') == 'AllowProjectCloudWatchAlarms'], 'CloudWatch publish policy')
        expected = {f'arn:aws:cloudwatch:{REGION}:{ACCOUNT}:alarm:{PREFIX}-{n}' for n in ('healthy-hosts-low','alb-5xx-high','ec2-cpu-high','rds-storage-low')}
        require(st['Effect'] == 'Allow' and st['Principal'] == {'Service':'cloudwatch.amazonaws.com'} and st['Action'] == 'sns:Publish' and st['Resource'] == TOPIC and st['Condition']['StringEquals']['aws:SourceAccount'] == ACCOUNT and set(st['Condition']['ArnEquals']['aws:SourceArn']) == expected, 'SNS CloudWatch publish restriction mismatch')

    def identity(self):
        identity = aws('sts','get-caller-identity')
        require(identity.get('Account') == ACCOUNT and identity.get('Arn') == VALIDATION_ARN,
                'unexpected AWS validation identity')

    def checks(self):
        return [('T01','HTTP smoke test',self.http),('T02','ALB and listener',self.load_balancer),('T03','Target health',self.targets),('T04','EC2 health and isolation',self.instances),('T05','ASG availability',self.asg),('T06','RDS configuration',self.database),('T07','Security group isolation',self.network),('T08','S3 security',self.storage),('T09','S3 lifecycle',self.lifecycle),('T10','CloudWatch',self.monitoring),('T11','SNS configuration',self.sns),('T12','Network topology and ownership',self.topology)]


def run(validator, wait_seconds):
    try:
        print('[INFO] PRE AWS identity verification', flush=True)
        validator.identity()
    except (CheckError, KeyError, TypeError, ValueError):
        print('[FAIL] PRE AWS identity verification', flush=True)
        return [{'id':'PRE','name':'AWS identity','status':'FAIL','detail':'AWS identity check failed'}]
    print('[PASS] PRE AWS identity verification', flush=True)
    pending = validator.checks()
    results = {}
    deadline = time.monotonic()+wait_seconds
    attempt = 0
    while pending:
        attempt += 1
        retry = []
        for ident, name, fn in pending:
            print(f'[INFO] {ident} {name} — attempt {attempt}', flush=True)
            try:
                fn()
                results[ident] = {'id':ident,'name':name,'status':'PASS','detail':'Verified'}
                print(f'[PASS] {ident} {name} — attempt {attempt}', flush=True)
            except CheckError as exc:
                results[ident] = {'id':ident,'name':name,'status':'FAIL','detail':str(exc)}
                retry.append((ident,name,fn))
                print(f'[WARN] {ident} {name} — attempt {attempt} failed; retry pending', flush=True)
            except (KeyError, TypeError, ValueError, IndexError):
                results[ident] = {'id':ident,'name':name,'status':'FAIL','detail':'Unexpected AWS response shape'}
                retry.append((ident,name,fn))
                print(f'[WARN] {ident} {name} — attempt {attempt} failed; retry pending', flush=True)
        if not retry or time.monotonic() >= deadline:
            break
        pending = retry
        print(f'[INFO] Retrying {len(retry)} TEST validation check(s) in up to 30 seconds.', flush=True)
        time.sleep(min(30,max(0,deadline-time.monotonic())))
    print('[INFO] TEST runtime validation final results', flush=True)
    for result in (results[k] for k in sorted(results)):
        print(f"[{result['status']}] {result['id']} {result['name']} — final", flush=True)
    return [results[k] for k in sorted(results)]


def report_runtime_counts(results):
    runtime_ids = {f'T{i:02d}' for i in range(1, 13)}
    passed = {r['id'] for r in results if r['id'] in runtime_ids and r['status'] == 'PASS'}
    failed = {r['id'] for r in results if r['id'] in runtime_ids and r['status'] == 'FAIL'}
    skipped = len(runtime_ids - passed - failed)
    print(f'[INFO] TEST runtime results: {len(passed)}/12 passed, '
          f'{len(failed)} failed, {skipped} not executed.', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backup-days',type=int,required=True,choices=range(1,36),help='Approved TEST backup retention')
    p.add_argument('--wait-seconds',type=int,default=600,choices=range(0,1801),metavar='0..1800')
    p.add_argument('--report',type=Path,required=True,help='New JSON report path, preferably outside repository')
    args = p.parse_args()
    # Reserve a new report before contacting AWS; never overwrite an existing file.
    args.report.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd = os.open(args.report,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except OSError:
        p.error('report path must be writable and not already exist')
    with os.fdopen(fd,'w',encoding='utf-8') as f:
        results = run(Validator(args.backup_days),args.wait_seconds)
        passed = len(results) == 12 and all(r['status']=='PASS' for r in results)
        json.dump({'environment':'test','region':REGION,'timestamp':dt.datetime.now(dt.timezone.utc).isoformat(),'status':'PASS' if passed else 'FAIL','checks':results},f,indent=2)
        f.write('\n')
    report_runtime_counts(results)
    return 0 if passed else 1

if __name__ == '__main__':
    raise SystemExit(main())
