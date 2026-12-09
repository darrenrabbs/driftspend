# DriftSpend

## Use it

```bash
git clone https://github.com/darrenrabbs/driftspend.git
cd driftspend
./setup.sh
```

DriftSpend emails you a short report on your AWS bill every Monday: last week's total and how it changed, the
services whose spend moved by $0.50 or more, the top services and regions, and where the month is heading. It runs in
your own AWS account: a Lambda stores each day's cost from Cost Explorer in DynamoDB, and another builds the email
from those rows and sends it through SES. If either fails, a CloudWatch alarm emails you.

<p align="center"><img src="docs/images/architecture.svg" width="760" alt="What gets deployed: EventBridge runs the collector Lambda daily at 02:00 UTC; it queries Cost Explorer and writes to a DynamoDB table. On Mondays EventBridge runs the reporter Lambda, which reads the table and sends the email through SES. CloudWatch alarms on either Lambda's errors email the recipients through an SNS topic."></p>

<p align="center"><img src="docs/images/email.png" width="480" alt="The weekly email, rendered from the test data: the week's total and change, a 14-day chart, what changed, top services and regions."></p>

<p align="center"><sub>The email, rendered from the test suite's made-up data.</sub></p>

### Set it up

You need **Node 20 or later** (with npm), **AWS CLI v2** and credentials for the account to monitor, with a region
set (`AWS_REGION` or your profile). Open Cost Explorer once in the Billing console to enable it, and allow up to a day
for its data to appear.

`./setup.sh` asks before it changes anything, and you can run it again at any time: each step prints `✓` if it's
already done, `→` when it acts, or `✗` with what to do.

1. **Prerequisites:** checks the tools and your credentials, then asks to confirm the account and region.
2. **Configuration:** asks for the sender and recipients, and writes `driftspend.json`.
3. **CDK bootstrap:** finds how the account was bootstrapped (writing a custom qualifier to `infra/cdk.context.json`),
   or offers to bootstrap it.
4. **SES:** creates the email identities that are missing, then waits while you click each verification link. In the
   SES sandbox that's the sender and every recipient; outside it, only the sender.
5. **Deploy:** shows the `cdk diff` and deploys only if you say yes.
6. **Alarm emails:** waits while each recipient clicks "Confirm subscription" in the email from AWS Notifications.
7. **History:** if the cost table is empty, loads the last 92 days from Cost Explorer.
8. **Proof:** runs the report as a dry run, prints its subject, and says when the first email will arrive.

### What it costs

About $0.50 a month:
- Cost Explorer API requests, at $0.01 each: one a day, about $0.30 a month, and about one cent for a backfill.
- Two CloudWatch alarms, at $0.10 each a month (free within the free tier's 10).
- Lambda, DynamoDB, SES and SNS, which stay at a few cents or nothing at this volume.

The email's footer shows what DriftSpend's own Cost Explorer calls cost that week.

### Known behaviour

- The week that contains the 1st of the month includes monthly charges, such as Route 53 hosted zones and tax, so it
  usually shows a jump that isn't new spending.
- Amounts are unblended cost in USD, before credits and refunds. Cost Explorer revises the last few days, so the
  collector re-collects the last 3 days every run.
- In an AWS Organizations management account, Cost Explorer returns all linked accounts together.
- Schedules run in UTC.

### Configuration

| Setting | Required | Default | Meaning |
|---|---|---|---|
| `sender` | yes | | The address the weekly report comes from |
| `recipients` | yes | | Who gets the report and the failure alarms |
| `topN` | no | 5 | How many services the report lists |
| `reportHourUtc` | no | 9 | The hour (UTC) on Monday when the report goes out |

They live in `driftspend.json` at the repo root (git-ignored; `setup.sh` writes it, or copy
`driftspend.example.json`). CDK context wins over the file:

```bash
npx cdk deploy -c sender=reports@example.com -c recipients=you@example.com,team@example.com
```

Synth stops with an error if `sender` or `recipients` is missing or isn't an email address. After changing the file,
run `./setup.sh` again (or `cd infra && npx cdk diff && npx cdk deploy`).

### Without the script

The same steps by hand, from the repo root.

**Configure.** `cp driftspend.example.json driftspend.json` and put your addresses in it.

**Bootstrap.** Once per account and region: `cd infra && npm ci && npx cdk bootstrap`. If the account was already
bootstrapped with a custom qualifier, put it in `infra/cdk.context.json` (git-ignored):

```json
{ "@aws-cdk/core:bootstrapQualifier": "abc123" }
```

**SES.** New accounts are in the SES sandbox and can only send to verified addresses. Until you
[leave the sandbox](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html), verify the sender and
every recipient, in the region you deploy to, and click the link in each verification email:

```bash
aws sesv2 create-email-identity --email-identity reports@example.com
aws sesv2 create-email-identity --email-identity you@example.com
```

**Deploy.**

```bash
cd infra
npm ci
npx cdk diff
npx cdk deploy
```

The stack is named `InfraStack`. Each recipient gets an email from AWS Notifications: click "Confirm subscription", or
the failure alarms won't reach them.

**Backfill.** The collector runs daily at 02:00 UTC. To load history straight away, run it once for the last 3 months
(use your own dates, ending yesterday):

```bash
COLLECTOR=$(aws cloudformation describe-stacks --stack-name InfraStack \
  --query "Stacks[0].Outputs[?OutputKey=='CollectorLambdaName'].OutputValue" --output text)
aws lambda invoke --function-name "$COLLECTOR" --cli-binary-format raw-in-base64-out --cli-read-timeout 300 \
  --payload '{"start": "2026-09-08", "end": "2026-12-07"}' /dev/stdout
```

It returns `"ok": true` and the number of rows written.

**Run the report by hand.** The reporter sends every Monday at `reportHourUtc`, covering the last complete
Monday–Sunday week. To see it without sending, use a dry run; `weekEnding` (a Sunday) picks another week:

```bash
REPORTER=$(aws cloudformation describe-stacks --stack-name InfraStack \
  --query "Stacks[0].Outputs[?OutputKey=='ReporterLambdaName'].OutputValue" --output text)
aws lambda invoke --function-name "$REPORTER" --cli-binary-format raw-in-base64-out \
  --payload '{"dryRun": true, "weekEnding": "2026-12-06"}' /dev/stdout
```

A dry run returns the subject and the plain text, and writes the HTML to the reporter's log. Leave out `dryRun` to
send the email.

### Remove it

`cd infra && npx cdk destroy`. The cost table is retained, so you keep the history; delete it yourself when you no
longer want it. Its name starts with `InfraStack-Costs`: `aws dynamodb list-tables` shows it.

## Develop it

**Tests.** Infrastructure tests with jest, Lambda tests with pytest (Python 3.11 or later; the Lambdas run on 3.13):

```bash
cp driftspend.example.json driftspend.json   # if you haven't run setup.sh
cd infra && npm ci && npx cdk synth -q && npx jest && cd ..
python3 -m venv .venv && . .venv/bin/activate
pip install boto3 pytest
pytest
```

**justfile.** [`just`](https://just.systems) is optional: each recipe is a line or two running the commands above.

| Recipe | Does |
|---|---|
| `just test` | jest, then pytest |
| `just deploy` | `cdk diff`, then `cdk deploy` |
| `just backfill [start] [end]` | collects `start`..`end` inclusive; defaults to the 92 days ending yesterday |
| `just report [weekEnding]` | a dry run for the week ending that Sunday; defaults to the last complete week |
| `just send [weekEnding]` | sends a real email for that week |

**CI.** Every pull request and push to `main` runs `shellcheck setup.sh`, `cdk synth`, jest and pytest
([workflow](.github/workflows/ci.yaml)).

**How it was built.**
- [ADR 0001](docs/adr/0001-use-cdk-over-terraform.md): why CDK in TypeScript.
- [Security policy](SECURITY.md) and [licence](LICENSE) (MIT).
