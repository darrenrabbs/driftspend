# Repeat tasks for DriftSpend. Optional: each recipe runs the same commands as the README.
# Needs just (https://just.systems); the dates default with node, which DriftSpend needs anyway.

stack := "InfraStack"
lambda := "aws cloudformation describe-stacks --stack-name " + stack + " --output text --query"

# jest (infra) and pytest (Lambdas)
test:
    cd infra && npx jest
    pytest

# show the diff against the deployed stack, then deploy (cdk asks before broadening permissions)
deploy:
    cd infra && npx cdk diff && npx cdk deploy

# collect Cost Explorer data for start..end, inclusive (default: the 92 days to yesterday)
backfill start=`node -p 'new Date(Date.now() - 92 * 864e5).toISOString().slice(0, 10)'` end=`node -p 'new Date(Date.now() - 864e5).toISOString().slice(0, 10)'`:
    aws lambda invoke --function-name "$({{lambda}} "Stacks[0].Outputs[?OutputKey=='CollectorLambdaName'].OutputValue")" --cli-binary-format raw-in-base64-out --cli-read-timeout 300 --payload '{"start": "{{start}}", "end": "{{end}}"}' /dev/stdout

# dry-run the report for the week ending weekEnding, a Sunday (default: the last complete week)
report weekEnding=`node -p 'new Date(Date.now() - ((new Date().getUTCDay() + 6) % 7 + 1) * 864e5).toISOString().slice(0, 10)'`:
    aws lambda invoke --function-name "$({{lambda}} "Stacks[0].Outputs[?OutputKey=='ReporterLambdaName'].OutputValue")" --cli-binary-format raw-in-base64-out --payload '{"dryRun": true, "weekEnding": "{{weekEnding}}"}' /dev/stdout

# send the real report email for the week ending weekEnding (default: the last complete week)
send weekEnding=`node -p 'new Date(Date.now() - ((new Date().getUTCDay() + 6) % 7 + 1) * 864e5).toISOString().slice(0, 10)'`:
    aws lambda invoke --function-name "$({{lambda}} "Stacks[0].Outputs[?OutputKey=='ReporterLambdaName'].OutputValue")" --cli-binary-format raw-in-base64-out --payload '{"weekEnding": "{{weekEnding}}"}' /dev/stdout
