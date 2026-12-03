"""Thought Coach on AWS (CDK). Scale to zero: only the upload API, storage and the website are
always there (pennies); the review worker starts when a game arrives and switches itself off.

    extension -> https://<domain>/api/recordings  (CloudFront -> HTTP API -> Lambda)
              -> S3 (recording) + SQS (job) + wake the worker (Auto Scaling group 0 -> 1)
    worker    -> reviews, publishes pages to the site bucket, strips the audio, switches off
    you       -> https://<domain>/games/<id>/story   (CloudFront -> site bucket)

Deploy (from deploy/cdk):  see deploy/README.md
"""

from __future__ import annotations

import os
import zipfile

import aws_cdk as cdk
from aws_cdk import (
    Duration, RemovalPolicy, Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_integrations as integrations,
    aws_autoscaling as autoscaling,
    aws_budgets as budgets,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cw_actions,
    aws_sns as sns,
    aws_sns_subscriptions as subs,
    aws_certificatemanager as acm,
    aws_cloudfront as cf,
    aws_cloudfront_origins as origins,
    aws_ec2 as ec2,
    aws_codebuild as codebuild,
    aws_ecr as ecr,
    aws_events as events,
    aws_events_targets as targets_ev,
    aws_s3_assets as s3_assets,
    aws_s3_deployment as s3_deploy,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_route53 as route53,
    aws_route53_targets as targets,
    aws_s3 as s3,
    aws_sqs as sqs,
)
from constructs import Construct

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WORKER_TYPE = "c7i.xlarge"  # 4 vCPU, 8 GB; only runs while reviewing
BUDGET_USD, BUDGET_WARN = 50, 50  # monthly budget; emails at 50% ($25), 100% ($50), and when the forecast passes it
BURST_MAX = 8  # spot servers for a backlog, on top of the warm one
BURST_TYPES = ["c7i.xlarge", "c6i.xlarge", "c6a.xlarge", "m7i.xlarge", "m6i.xlarge"]  # 4 vCPU each

# /games/<id> and /games/<id>/story are folders in the site bucket: serve their index.html.
REWRITE = """function handler(event) {
  var r = event.request;
  // Signed in and arriving at the front page from outside the site: on to your own page before anything is drawn
  // (the API checks the session and sends you there; a link to "home" from inside the site still shows the front page).
  if (r.uri === '/' && r.cookies && r.cookies.tc_session && r.cookies.tc_session.value) {
    var ref = r.headers.referer ? r.headers.referer.value : '', host = r.headers.host ? r.headers.host.value : '';
    if (ref.indexOf('https://' + host + '/') !== 0) {
      return { statusCode: 302, statusDescription: 'Found',
               headers: { location: { value: '/api/home' }, 'cache-control': { value: 'no-store' } } };
    }
  }
  if (r.uri.endsWith('/')) { r.uri += 'index.html'; }
  else if (r.uri.indexOf('.') === -1) { r.uri += '/index.html'; }
  return r;
}"""


SITE_DIR = os.path.join(ROOT, "deploy", "site")


def build_extension_zip() -> None:
    """The extension as a download for the setup page (until it is in the Chrome Web Store)."""
    src = os.path.join(ROOT, "extension")
    with zipfile.ZipFile(os.path.join(SITE_DIR, "thoughtcoach-extension.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(src)):
            if name.endswith((".js", ".json", ".html", ".png")):
                z.write(os.path.join(src, name), f"thoughtcoach-extension/{name}")


class ThoughtCoach(Stack):
    def __init__(self, scope: Construct, cid: str, *, domain: str | None, upload_key: str, owner: str | None,
                 budget_email: str | None = None, **kw) -> None:
        super().__init__(scope, cid, **kw)

        # ---- storage and queue
        data = s3.Bucket(self, "Data", encryption=s3.BucketEncryption.S3_MANAGED, enforce_ssl=True,
                         block_public_access=s3.BlockPublicAccess.BLOCK_ALL, removal_policy=RemovalPolicy.RETAIN,
                         # The extension uploads recordings straight here with a one-time signed link.
                         cors=[s3.CorsRule(allowed_methods=[s3.HttpMethods.PUT], allowed_origins=["*"],
                                           allowed_headers=["*"], max_age=3000)],
                         # Backups: every overwrite or delete keeps the old copy for 30 days, so a bug or a bad
                         # delete can be undone. Uploads waiting to be read (they can hold voice) are gone for good
                         # a day after they're deleted, backups included.
                         versioned=True,
                         lifecycle_rules=[
                             s3.LifecycleRule(prefix="incoming/", expiration=Duration.days(1),
                                              noncurrent_version_expiration=Duration.days(1)),
                             s3.LifecycleRule(noncurrent_version_expiration=Duration.days(30),
                                              expired_object_delete_marker=True)])
        site = s3.Bucket(self, "Site", encryption=s3.BucketEncryption.S3_MANAGED, enforce_ssl=True,
                         block_public_access=s3.BlockPublicAccess.BLOCK_ALL, removal_policy=RemovalPolicy.RETAIN)
        dead = sqs.Queue(self, "FailedReviews", retention_period=Duration.days(14))
        jobs = sqs.Queue(self, "Reviews", visibility_timeout=Duration.minutes(30),
                         dead_letter_queue=sqs.DeadLetterQueue(max_receive_count=4, queue=dead))
        # Low priority: re-reviews and old games uploaded in bulk. Workers take from it only when the
        # main queue is empty, so a game just played never waits behind a backlog.
        backfill = sqs.Queue(self, "Backfill", visibility_timeout=Duration.minutes(30),
                             dead_letter_queue=sqs.DeadLetterQueue(max_receive_count=4, queue=dead))

        # ---- review worker: scale to zero
        vpc = ec2.Vpc.from_lookup(self, "Vpc", is_default=True)
        # The worker image is built in AWS (CodeBuild), not on your PC: the source is uploaded, CodeBuild
        # runs the Dockerfile and pushes thoughtcoach-worker:latest. Start a build after each deploy
        # (deploy/README.md); the worker always pulls :latest.
        repo = ecr.Repository(self, "WorkerRepo", repository_name="thoughtcoach-worker",
                              removal_policy=RemovalPolicy.RETAIN,
                              lifecycle_rules=[ecr.LifecycleRule(max_image_count=3)])
        source = s3_assets.Asset(self, "Source", path=ROOT, exclude=[
            ".venv", "out", "out_3b", "games", "recordings", "extension", "userscript", "deploy/cdk/cdk.out",
            "**/__pycache__", ".pytest_cache", ".git", "deploy/.upload-key", "**/.venv", "deploy/site"])
        build = codebuild.Project(
            self, "WorkerBuild", project_name="thoughtcoach-worker-build",
            source=codebuild.Source.s3(bucket=source.bucket, path=source.s3_object_key),
            environment=codebuild.BuildEnvironment(build_image=codebuild.LinuxBuildImage.STANDARD_7_0,
                                                   privileged=True, compute_type=codebuild.ComputeType.MEDIUM),
            timeout=Duration.minutes(60),
            environment_variables={"REPO": codebuild.BuildEnvironmentVariable(value=repo.repository_uri)},
            build_spec=codebuild.BuildSpec.from_object({
                "version": "0.2",
                "phases": {
                    "pre_build": {"commands": [
                        f"aws ecr get-login-password --region {self.region} | docker login --username AWS "
                        f"--password-stdin {self.account}.dkr.ecr.{self.region}.amazonaws.com"]},
                    "build": {"commands": [r"sed -i 's/\r$//' deploy/worker/entrypoint.sh",
                                           "docker build -f deploy/worker/Dockerfile -t $REPO:latest ."]},
                    "post_build": {"commands": ["docker push $REPO:latest"]},
                }}))
        source.grant_read(build)
        repo.grant_pull_push(build)
        role = iam.Role(self, "WorkerRole", assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
                        managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name("AmazonSSMManagedInstanceCore")])
        data.grant_read_write(role)
        site.grant_read_write(role)
        jobs.grant_consume_messages(role)
        backfill.grant_consume_messages(role)
        repo.grant_pull(role)
        role.add_to_policy(iam.PolicyStatement(
            actions=["autoscaling:SetDesiredCapacity", "autoscaling:DescribeAutoScalingInstances",
                     "autoscaling:DescribeAutoScalingGroups",
                     "autoscaling:CompleteLifecycleAction", "autoscaling:TerminateInstanceInAutoScalingGroup"],
            resources=["*"]))

        # First boot only: docker, the settings, and a service that runs deploy/worker/boot.sh on EVERY
        # start (servers wait stopped in the warm pool, so a review starts an existing server).
        with open(os.path.join(ROOT, "deploy", "worker", "boot.sh"), encoding="utf-8") as f:
            boot = f.read().replace("\r\n", "\n")
        unit = "\n".join(["[Unit]", "Description=Thought Coach worker", "After=network-online.target docker.service",
                          "Wants=network-online.target", "Requires=docker.service", "", "[Service]", "Type=simple",
                          "ExecStart=/opt/thoughtcoach/boot.sh", "Restart=no", "", "[Install]", "WantedBy=multi-user.target"])
        sg = ec2.SecurityGroup(self, "WorkerSg", vpc=vpc, allow_all_outbound=True, description="no inbound")

        def worker_template(cid: str, extra: list[str]) -> ec2.LaunchTemplate:
            env = "\n".join([f"REGION={self.region}", f"REPO={repo.repository_uri}", f"QUEUE={jobs.queue_url}",
                             f"BACKFILL={backfill.queue_url}", f"DATA={data.bucket_name}", f"SITE={site.bucket_name}"]
                            + extra)
            user_data = ec2.UserData.for_linux()
            user_data.add_commands(
                "dnf install -y docker && systemctl enable --now docker",
                "mkdir -p /opt/thoughtcoach",
                f"cat > /etc/thoughtcoach.env <<'TCENV'\n{env}\nTCENV",
                f"cat > /opt/thoughtcoach/boot.sh <<'TCBOOT'\n{boot}\nTCBOOT",
                "chmod +x /opt/thoughtcoach/boot.sh",
                f"cat > /etc/systemd/system/thoughtcoach.service <<'TCUNIT'\n{unit}\nTCUNIT",
                "systemctl daemon-reload && systemctl enable thoughtcoach.service && systemctl start --no-block thoughtcoach.service",
            )
            return ec2.LaunchTemplate(
                self, cid, instance_type=ec2.InstanceType(WORKER_TYPE),
                machine_image=ec2.MachineImage.latest_amazon_linux2023(), role=role, user_data=user_data,
                security_group=sg, associate_public_ip_address=True,
                block_devices=[ec2.BlockDevice(device_name="/dev/xvda",
                                               volume=ec2.BlockDeviceVolume.ebs(40, volume_type=ec2.EbsDeviceVolumeType.GP3))],
                require_imdsv2=True)

        # Burst: spot servers (much cheaper; if AWS takes one back, its review returns to the queue)
        # started only for a backlog, gone two minutes after the queues are empty. Several instance
        # types, so spot capacity is easy to find.
        burst_template = worker_template("BurstTemplate", ["ROLE=burst", "IDLE=2"])
        burst = autoscaling.AutoScalingGroup(
            self, "Burst", vpc=vpc, min_capacity=0, max_capacity=BURST_MAX,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            mixed_instances_policy=autoscaling.MixedInstancesPolicy(
                launch_template=burst_template,
                launch_template_overrides=[autoscaling.LaunchTemplateOverrides(instance_type=ec2.InstanceType(t))
                                           for t in BURST_TYPES],
                instances_distribution=autoscaling.InstancesDistribution(
                    on_demand_base_capacity=0, on_demand_percentage_above_base_capacity=0,
                    spot_allocation_strategy=autoscaling.SpotAllocationStrategy.PRICE_CAPACITY_OPTIMIZED)))
        template = worker_template("WorkerTemplate", ["ROLE=warm", "IDLE=10", f"BURST={burst.auto_scaling_group_name}"])
        group = autoscaling.AutoScalingGroup(
            self, "Workers", vpc=vpc, launch_template=template, min_capacity=0, max_capacity=1,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC))
        # One server waits stopped (disk only, ~$3/month) with the image and models already pulled:
        # a review starts it in well under a minute instead of building a server from scratch.
        group.add_warm_pool(min_size=0, max_group_prepared_capacity=1, pool_state=autoscaling.PoolState.STOPPED,
                            reuse_on_scale_in=True)  # one server in all: reviewing, or parked here
        # The server says when it is ready (image pulled), both entering the pool and leaving it.
        group.add_lifecycle_hook("Ready", lifecycle_hook_name="thoughtcoach-ready",
                                 lifecycle_transition=autoscaling.LifecycleTransition.INSTANCE_LAUNCHING,
                                 heartbeat_timeout=Duration.minutes(15), default_result=autoscaling.DefaultResult.CONTINUE)

        # ---- upload API
        api_fn = lambda_.Function(
            self, "Api", runtime=lambda_.Runtime.PYTHON_3_12, handler="handler.handler",
            code=lambda_.Code.from_asset(os.path.join(ROOT, "deploy", "api")), timeout=Duration.seconds(20),
            memory_size=512, environment={"TC_DATA_BUCKET": data.bucket_name, "TC_SITE_BUCKET": site.bucket_name,
                                          "TC_QUEUE_URL": jobs.queue_url, "TC_WORKER_GROUP": group.auto_scaling_group_name,
                                          "TC_BACKFILL_URL": backfill.queue_url, "TC_BURST_GROUP": burst.auto_scaling_group_name,
                                          "TC_UPLOAD_KEY": upload_key, "TC_DOMAIN": domain or "",
                                          "TC_OWNER": owner or "", "TC_DEAD_URL": dead.queue_url})
        data.grant_read_write(api_fn)
        site.grant_read_write(api_fn)
        jobs.grant_send_messages(api_fn)
        backfill.grant_send_messages(api_fn)
        jobs.grant(api_fn, "sqs:GetQueueAttributes")
        backfill.grant(api_fn, "sqs:GetQueueAttributes")
        dead.grant(api_fn, "sqs:GetQueueAttributes")  # the admin page says when a review has been given up on
        api_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["autoscaling:SetDesiredCapacity", "autoscaling:DescribeAutoScalingGroups",
                     "autoscaling:DescribeWarmPool"], resources=["*"]))
        # Every 5 minutes: reviews waiting and no worker running? Start one (a worker that stopped
        # mid-review leaves its game to come back to the queue with nothing to wake a server for it).
        events.Rule(self, "Watchdog", schedule=events.Schedule.rate(Duration.minutes(5)),
                    targets=[targets_ev.LambdaFunction(api_fn, event=events.RuleTargetInput.from_object({"tc": "watchdog"}))])
        http = apigw.HttpApi(self, "Http", default_integration=integrations.HttpLambdaIntegration("ApiInt", api_fn))

        # ---- website (pages) + /api through one CloudFront distribution
        cert = zone = None
        if domain:
            zone = route53.HostedZone.from_lookup(self, "Zone", domain_name=domain)
            cert = acm.Certificate(self, "Cert", domain_name=domain,
                                   validation=acm.CertificateValidation.from_dns(zone))
        api_origin = origins.HttpOrigin(f"{http.api_id}.execute-api.{self.region}.amazonaws.com")
        api_behavior = cf.BehaviorOptions(
            origin=api_origin, allowed_methods=cf.AllowedMethods.ALLOW_ALL, cache_policy=cf.CachePolicy.CACHING_DISABLED,
            origin_request_policy=cf.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
            viewer_protocol_policy=cf.ViewerProtocolPolicy.HTTPS_ONLY)
        rewrite = cf.Function(self, "Rewrite", code=cf.FunctionCode.from_inline(REWRITE))
        dist = cf.Distribution(
            self, "Web", default_root_object="index.html",
            domain_names=[domain] if domain else None, certificate=cert,
            default_behavior=cf.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site),
                viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                function_associations=[cf.FunctionAssociation(function=rewrite, event_type=cf.FunctionEventType.VIEWER_REQUEST)]),
            # A page that isn't in the bucket comes back from S3 as a bare XML "Access Denied" (403): show the site's own
            # "that page isn't here" instead, as a 404. This applies to every origin, so the API never answers 403 itself
            # (handler.PRIVATE_STATUS): its 401s and 404s go through untouched.
            error_responses=[cf.ErrorResponse(http_status=403, response_http_status=404, response_page_path="/404/index.html",
                                              ttl=Duration.seconds(30))],
            # Players' reviews and live status go through the API, which serves them only to the player, to a share link,
            # or to anyone when the player made them public (never straight from the bucket).
            additional_behaviors={"/api/*": api_behavior, "/health": api_behavior, "/u/*": api_behavior, "/status/*": api_behavior})
        # The landing and setup pages, and the extension download. Never removes anything else
        # (the players' review pages live in the same bucket).
        build_extension_zip()
        # The pages' research figures are filled from the one published file on every deploy, so a regenerated
        # stats.json can't go out next to pages still showing the previous numbers.
        import importlib.util
        _ps = importlib.util.spec_from_file_location("publish_stats", os.path.join(ROOT, "deploy", "publish_stats.py"))
        _mod = importlib.util.module_from_spec(_ps); _ps.loader.exec_module(_mod); _mod.main()
        # The example videos and their opening frames get a new file name whenever they change, so browsers and
        # the CDN may keep them: the homepage video starts without re-checking them on every visit.
        media = ["example/*.mp4", "example/*.jpg", "example/*.m4a"]
        s3_deploy.BucketDeployment(
            self, "SiteMedia", destination_bucket=site, sources=[s3_deploy.Source.asset(SITE_DIR)], prune=False,
            exclude=["*"], include=media,
            cache_control=[s3_deploy.CacheControl.from_string("public, max-age=31536000, immutable")])
        s3_deploy.BucketDeployment(
            self, "SitePages", destination_bucket=site, sources=[s3_deploy.Source.asset(SITE_DIR)], prune=False, exclude=media,
            cache_control=[s3_deploy.CacheControl.from_string("no-cache")], distribution=dist,
            distribution_paths=["/*"])
        if zone:
            route53.ARecord(self, "Alias", zone=zone, target=route53.RecordTarget.from_alias(targets.CloudFrontTarget(dist)))

        cdk.CfnOutput(self, "Url", value=f"https://{domain or dist.distribution_domain_name}")
        cdk.CfnOutput(self, "WorkerGroup", value=group.auto_scaling_group_name)
        cdk.CfnOutput(self, "WorkerBuildProject", value=build.project_name)
        cdk.CfnOutput(self, "DataBucket", value=data.bucket_name)
        cdk.CfnOutput(self, "SiteBucket", value=site.bucket_name)
        cdk.CfnOutput(self, "BurstGroup", value=burst.auto_scaling_group_name)
        cdk.CfnOutput(self, "BackfillQueue", value=backfill.queue_url)

        # ---- alerts by email (the same address as the budget's, confirmed once by its owner): the API failing,
        # being throttled, or a review that failed twice and was set aside.
        if budget_email:
            topic = sns.Topic(self, "Alerts", display_name="Thought Coach alerts")
            topic.add_subscription(subs.EmailSubscription(budget_email))
            # the five-minute check also mails what a person should look at: a game waiting, a stuck or failed review, feedback
            topic.grant_publish(api_fn)
            api_fn.add_environment("TC_ALERT_TOPIC", topic.topic_arn)
            for cid_, metric, name in (
                    ("ApiErrors", api_fn.metric_errors(period=Duration.minutes(5), statistic="Sum"), "The website's API is failing"),
                    ("ApiThrottles", api_fn.metric_throttles(period=Duration.minutes(5), statistic="Sum"), "The website's API is being throttled"),
                    ("FailedReview", dead.metric_approximate_number_of_messages_visible(period=Duration.minutes(5), statistic="Maximum"),
                     "A game review failed twice and was set aside")):
                cloudwatch.Alarm(self, cid_, metric=metric, threshold=1, evaluation_periods=1, alarm_description=name,
                                 comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                                 treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
                                 ).add_alarm_action(cw_actions.SnsAction(topic))

        # ---- a monthly budget that emails before a runaway queue becomes a surprise bill. The address
        # is passed at deploy time (-c budget_email=...), never kept in this public code.
        if budget_email:
            alerts = [("ACTUAL", BUDGET_WARN), ("ACTUAL", 100), ("FORECASTED", 100)]
            budgets.CfnBudget(
                self, "Budget",
                budget=budgets.CfnBudget.BudgetDataProperty(
                    budget_name="thoughtcoach-monthly", budget_type="COST", time_unit="MONTHLY",
                    budget_limit=budgets.CfnBudget.SpendProperty(amount=BUDGET_USD, unit="USD")),
                notifications_with_subscribers=[
                    budgets.CfnBudget.NotificationWithSubscribersProperty(
                        notification=budgets.CfnBudget.NotificationProperty(
                            notification_type=kind, comparison_operator="GREATER_THAN", threshold=pct,
                            threshold_type="PERCENTAGE"),
                        subscribers=[budgets.CfnBudget.SubscriberProperty(subscription_type="EMAIL",
                                                                          address=budget_email)])
                    for kind, pct in alerts])


app = cdk.App()
key = app.node.try_get_context("upload_key")
if not key:
    raise SystemExit("pass the upload key: -c upload_key=<secret> (see deploy/README.md)")
ThoughtCoach(app, "ThoughtCoach", domain=app.node.try_get_context("domain"), upload_key=key,
             owner=app.node.try_get_context("owner"), budget_email=app.node.try_get_context("budget_email"),
             env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"))
app.synth()
