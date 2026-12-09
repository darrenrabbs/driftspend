#!/usr/bin/env bash
# DriftSpend setup: takes a fresh clone to a running deployment. Every step checks before it acts, so it's safe to
# run again. Needs Node 20+, npm, AWS CLI v2 and credentials for the account. Runs on the bash 3.2 macOS ships.
set -euo pipefail
set -f # no globbing: addresses are split on spaces, and must never expand
cd "$(dirname "$0")"

STACK=InfraStack
CONTEXT=infra/cdk.context.json
QUALIFIER_KEY=@aws-cdk/core:bootstrapQualifier
WAIT_SECONDS=900 # 15 minutes for each email confirmation step
TMP=$(mktemp -d)
on_exit() { local rc=$?; rm -rf "$TMP"; [[ $rc -eq 0 || $rc -eq 130 || -n ${failed:-} ]] ||
  echo "  ✗ Stopped in step ${current_step:-0}: the error is above. Fix it, then re-run ./setup.sh" >&2; }
trap on_exit EXIT

step() { current_step=$*; printf '\n%s\n' "$*"; }
ok() { echo "  ✓ $*"; }
act() { echo "  → $*"; }
warn() { echo "  ✗ $*"; }
fail() { warn "$*" >&2; failed=1; exit 1; }
info() { echo "    $*"; }
contains() { local w; for w in $2; do [[ $w == "$1" ]] && return 0; done; return 1; }
looks_like_email() { local re='^[^@[:space:],"\\]+@[^@[:space:],"\\]+\.[^@[:space:],"\\]+$'; [[ $1 =~ $re ]]; }
set_json() { # set_json file key json: merges one key into a JSON file, creating it if needed
  node -e 'const fs = require("fs"), [f, k, v] = process.argv.slice(1);
    const c = fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, "utf8")) : {};
    fs.writeFileSync(f, JSON.stringify({ ...c, [k]: JSON.parse(v) }, null, 2) + "\n");' "$@"
}
confirm() { # confirm "question" [y|n]: true for yes; the default is what Enter means
  local reply="" hint="[y/N]" default=${2:-n}; [[ $default == y ]] && hint="[Y/n]"
  read -r -p "  $1 $hint " reply || fail "No answer (stdin closed)"
  [[ ${reply:-$default} == [yY]* ]]
}
stack_resource() { # stack_resource AWS::Type: the physical ID of the stack's one resource of that type
  aws cloudformation describe-stack-resources --stack-name "$STACK" \
    --query "StackResources[?ResourceType=='$1'].PhysicalResourceId | [0]" --output text
}
invoke() { # invoke OutputKey payload: runs one of the stack's Lambdas; its result is in $TMP/out.json
  local fn err
  fn=$(aws cloudformation describe-stacks --stack-name "$STACK" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text)
  err=$(aws lambda invoke --function-name "$fn" --cli-binary-format raw-in-base64-out --cli-read-timeout 300 \
    --payload "$2" --query FunctionError --output text "$TMP/out.json")
  [[ $err == None ]] || { cat "$TMP/out.json" >&2; echo >&2; fail "$fn failed: its error is above"; }
}
identity_status() { # identity_status address: SES VerificationStatus (SUCCESS, PENDING, FAILED...) or MISSING
  local out
  if out=$(aws sesv2 get-email-identity --email-identity "$1" --query VerificationStatus --output text 2>&1); then
    echo "$out"
  elif [[ $out != *NotFoundException* ]]; then
    echo "$out" >&2; return 1
  elif [[ $1 != *@* ]]; then
    echo MISSING
  else
    out=$(identity_status "${1#*@}") || return 1 # a verified domain covers the address
    if [[ $out == SUCCESS ]]; then echo SUCCESS; else echo MISSING; fi
  fi
}
install_deps() { # npm ci in infra/, once per run
  [[ -z ${npm_ready:-} ]] || return 0
  (cd infra && npm ci --no-audit --no-fund --loglevel=error) >"$TMP/npm.log" 2>&1 ||
    { cat "$TMP/npm.log" >&2; fail "npm ci failed in infra/: its output is above"; }
  npm_ready=1
}

step "1. Prerequisites"
command -v node >/dev/null || fail "Node.js is missing: install Node 20 or later (https://nodejs.org), then re-run"
[[ $(node -p 'process.versions.node.split(".")[0]') -ge 20 ]] ||
  fail "Node $(node -v) is too old: install Node 20 or later (https://nodejs.org), then re-run"
command -v npm >/dev/null || fail "npm is missing: it comes with Node (https://nodejs.org)"
command -v aws >/dev/null ||
  fail "The AWS CLI is missing: install v2 (https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)"
[[ $(aws --version 2>&1) == aws-cli/2.* ]] ||
  fail "$(aws --version 2>&1) isn't AWS CLI v2: install v2 (https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)"
account=$(aws sts get-caller-identity --query Account --output text) ||
  fail "AWS credentials don't work (AWS's error is above): sign in, e.g. aws sso login or aws configure, then re-run"
region=${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region || true)}}
[[ -n $region ]] || fail "No AWS region: set one, e.g. export AWS_REGION=us-east-1, then re-run"
export AWS_REGION=$region AWS_DEFAULT_REGION=$region
ok "Node $(node -v), npm $(npm -v), $(aws --version 2>&1 | cut -d' ' -f1); AWS account $account, region $region"
confirm "Deploy DriftSpend to account $account in $region?" ||
  fail "Stopped. To use another account or region, set AWS_PROFILE or AWS_REGION and re-run"

step "2. Configuration"
config_ok=""
if [[ -f driftspend.json ]]; then
  sender=$(node -p 'require("./driftspend.json").sender || ""')
  recipients=$(node -p 'String([].concat(require("./driftspend.json").recipients || [])).split(",")
    .map(s => s.trim()).filter(Boolean).join(" ")')
  info "sender: $sender; recipients: ${recipients// /, }"
  for a in $sender $recipients; do looks_like_email "$a" || bad="${bad:-} $a"; done
  if [[ -z $sender || -n ${bad:-} ]]; then warn "Not email addresses:${bad:- (no sender)}. Enter them again"
  elif confirm "Keep these addresses?" y; then config_ok=1; fi
fi
if [[ -n $config_ok ]]; then
  ok "Using driftspend.json"
else
  until read -r -p "  Sender address (the report comes from it): " sender || fail "No answer (stdin closed)"
    looks_like_email "$sender"; do warn "\"$sender\" doesn't look like an email address"; done
  while :; do
    read -r -p "  Recipients (comma-separated): " list || fail "No answer (stdin closed)"
    recipients="" bad=""
    for r in ${list//,/ }; do
      if looks_like_email "$r"; then recipients="$recipients $r"; else bad="$bad $r"; fi
    done
    recipients=${recipients# }
    [[ -n $recipients && -z $bad ]] && break
    warn "Not email addresses:${bad:- (none given)}"
  done
  set_json driftspend.json sender "\"$sender\""
  set_json driftspend.json recipients "[\"${recipients// /\",\"}\"]"
  act "Wrote driftspend.json"
fi

step "3. CDK bootstrap"
# A qualifier counts if its SSM parameter exists and a bootstrap stack owns it: a stale parameter means no roles.
params=$(aws ssm get-parameters-by-path --path /cdk-bootstrap/ --recursive --query 'Parameters[].Name' --output text)
owned=$(aws cloudformation describe-stacks \
  --query "Stacks[].Parameters[?ParameterKey=='Qualifier'].ParameterValue[]" --output text)
live="" count=0
for name in $params; do
  [[ $name == /cdk-bootstrap/*/version ]] || continue
  q=${name#/cdk-bootstrap/} && q=${q%/version}
  if contains "$q" "$owned" && ! contains "$q" "$live"; then live="$live $q" && count=$((count + 1)); fi
done
current=$(node -p 'const fs = require("fs"), f = process.argv[1];
  fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, "utf8"))[process.argv[2]] || "" : ""' "$CONTEXT" "$QUALIFIER_KEY")
if [[ -n $current ]] && contains "$current" "$live"; then
  ok "Bootstrapped, with qualifier $current from $CONTEXT"
elif [[ -n $current ]]; then
  fail "$CONTEXT names qualifier $current, which isn't bootstrapped in $region (bootstrapped:${live:- none}). Correct or remove it there, then re-run"
elif contains hnb659fds "$live"; then
  ok "Bootstrapped, with the default qualifier"
elif [[ $count -eq 1 ]]; then
  set_json "$CONTEXT" "$QUALIFIER_KEY" "\"${live# }\""
  act "Bootstrapped with custom qualifier ${live# }: wrote it to $CONTEXT"
elif [[ $count -gt 1 ]]; then
  info "This account and region are bootstrapped with several qualifiers:$live"
  read -r -p "  Which one should DriftSpend use? " q || fail "No answer (stdin closed)"
  contains "$q" "$live" || fail "\"$q\" isn't one of:$live. Re-run and pick one"
  set_json "$CONTEXT" "$QUALIFIER_KEY" "\"$q\""
  act "Wrote qualifier $q to $CONTEXT"
elif contains /cdk-bootstrap/hnb659fds/version "$params"; then
  fail "/cdk-bootstrap/hnb659fds/version is left from a deleted bootstrap and would make cdk bootstrap fail. Delete it (aws ssm delete-parameter --name /cdk-bootstrap/hnb659fds/version), then re-run"
elif confirm "CDK isn't bootstrapped in account $account, $region. Run npx cdk bootstrap now?"; then
  install_deps
  (cd infra && npx cdk bootstrap "aws://$account/$region")
  act "Bootstrapped account $account in $region"
else
  fail "Not bootstrapped. Run: cd infra && npm ci && npx cdk bootstrap aws://$account/$region, then re-run"
fi

step "4. SES"
production=$(aws sesv2 get-account --query ProductionAccessEnabled --output text)
if [[ $production == True ]]; then need=$sender && info "Out of the SES sandbox: only the sender must be verified"
else need="$sender $recipients" && info "In the SES sandbox: the sender and every recipient must be verified"; fi
addresses="" acted=""
for a in $need; do contains "$a" "$addresses" || addresses="$addresses $a"; done
for a in $addresses; do
  status=$(identity_status "$a")
  if [[ $status == MISSING ]]; then
    aws sesv2 create-email-identity --email-identity "$a" >/dev/null
    act "Created the SES identity $a: AWS has emailed it a verification link" && acted=1
  elif [[ $status == FAILED ]]; then
    fail "Verification of $a failed or expired. Remove it with: aws sesv2 delete-email-identity --email-identity $a, then re-run for a new link"
  fi
done
deadline=$((SECONDS + WAIT_SECONDS))
while :; do
  pending=""
  for a in $addresses; do
    status=$(identity_status "$a")
    [[ $status == SUCCESS ]] || pending="$pending $a"
  done
  [[ -z $pending ]] && break
  [[ $SECONDS -lt $deadline ]] ||
    fail "Still not verified after 15 minutes:$pending. Click the link in each verification email, then re-run ./setup.sh"
  info "Waiting for verification (click the link in each email from Amazon Web Services):$pending"
  acted=1 && sleep 20
done
if [[ -n $acted ]]; then act "Verified:$addresses"; else ok "Verified:$addresses"; fi

step "5. Deploy"
install_deps
diff=$(cd infra && npx cdk diff 2>&1) || { echo "$diff" >&2; fail "cdk diff failed: its output is above"; }
if [[ $diff == *"stacks with differences: 0"* ]]; then
  ok "$STACK matches the code: nothing to deploy"
else
  echo "$diff"
  confirm "Deploy these changes to $STACK?" || fail "Not deployed. Re-run ./setup.sh when you're ready"
  (cd infra && npx cdk deploy --require-approval never)
  act "Deployed $STACK"
fi

step "6. Alarm emails"
topic=$(stack_resource AWS::SNS::Topic)
subscriptions() { # subscriptions pending|confirmed: their endpoints
  local op="!=" && [[ $1 == pending ]] && op="=="
  aws sns list-subscriptions-by-topic --topic-arn "$topic" \
    --query "Subscriptions[?SubscriptionArn$op'PendingConfirmation'].Endpoint" --output text
}
deadline=$((SECONDS + WAIT_SECONDS)) acted=""
while :; do
  pending=$(subscriptions pending)
  [[ -n $pending ]] || break
  if [[ $SECONDS -ge $deadline ]]; then
    if confirm "Still unconfirmed after 15 minutes: $pending. Skip this step?"; then
      warn "Skipped: alarms won't reach $pending until they click \"Confirm subscription\" in the AWS Notifications email"
      break
    fi
    deadline=$((SECONDS + WAIT_SECONDS))
  fi
  info "Waiting: click \"Confirm subscription\" in the AWS Notifications email to $pending"
  acted=1 && sleep 20
done
confirmed=$(subscriptions confirmed) && pending=$(subscriptions pending)
for r in $recipients; do # SNS drops subscriptions left unconfirmed for days; CloudFormation won't recreate them
  contains "$r" "$confirmed $pending" || warn "$r has no alarm subscription. Run: aws sns subscribe --topic-arn $topic --protocol email --notification-endpoint $r, click the link it emails, and re-run"
done
if [[ -z $confirmed ]]; then warn "No confirmed subscriptions: alarms won't reach anyone"
elif [[ -n $acted ]]; then act "Alarms go to: $confirmed"; else ok "Alarms go to: $confirmed"; fi

step "7. History"
table=$(stack_resource AWS::DynamoDB::Table)
# The daily run writes the last 3 days, so history means rows from before last week (pk is DAY#yyyy-mm-dd).
cutoff=$(node -p 'JSON.stringify({ ":c": { S: "DAY#" + new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10) } })')
rows=$(aws dynamodb scan --table-name "$table" --select COUNT --filter-expression "pk < :c" \
  --expression-attribute-values "$cutoff" --query Count --output text)
if [[ $rows -gt 0 ]]; then
  ok "The cost table already has history: no backfill"
else
  range=$(node -p 'const day = n => new Date(Date.now() - n * 864e5).toISOString().slice(0, 10);
    JSON.stringify({ start: day(92), end: day(1) })')
  act "Backfilling from Cost Explorer: $range"
  invoke CollectorLambdaName "$range"
  info "$(node -p 'const r = require(process.argv[1]); r.days + " days, " + r.rows_written + " rows"' "$TMP/out.json")"
fi

step "8. Proof: a dry-run report"
invoke ReporterLambdaName '{"dryRun": true}'
node -e 'const r = require(process.argv[1]), days = /\d of 7 days collected/.exec(r.text);
  console.log("  ✓ " + r.start + " to " + r.end + ": \"" + r.subject + "\"\n    " + (days || ["? of 7 days collected"])[0]);' \
  "$TMP/out.json"
next=$(node -p 'const h = Number(require("./driftspend.json").reportHourUtc ?? 9), d = new Date();
  d.setUTCHours(h, 0, 0, 0);
  while (d.getUTCDay() !== 1 || d <= Date.now()) d.setUTCDate(d.getUTCDate() + 1);
  "Monday " + d.toISOString().slice(0, 10) + " at " + String(h).padStart(2, "0") + ":00 UTC"')
info "The next report email goes to ${recipients// /, } on $next."
printf '\nDriftSpend is set up. Repeat tasks are in the justfile; the README has the commands without just.\n'
