import { CfnOutput, Duration, RemovalPolicy, Stack, StackProps, Tags } from 'aws-cdk-lib';
import { AttributeType, BillingMode, Table } from 'aws-cdk-lib/aws-dynamodb';
import * as cloudwatch from 'aws-cdk-lib/aws-cloudwatch';
import * as cwActions from 'aws-cdk-lib/aws-cloudwatch-actions';
import * as events from 'aws-cdk-lib/aws-events';
import * as targets from 'aws-cdk-lib/aws-events-targets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sns from 'aws-cdk-lib/aws-sns';
import * as subscriptions from 'aws-cdk-lib/aws-sns-subscriptions';
import { Construct } from 'constructs';
import * as path from 'path';
import { DriftSpendConfig } from './config';

export interface InfraStackProps extends StackProps {
  config: DriftSpendConfig;
}

export class InfraStack extends Stack {
  constructor(scope: Construct, id: string, props: InfraStackProps) {
    super(scope, id, props);
    const { config } = props;

    Tags.of(this).add('Project', 'DriftSpend');

    const table = new Table(this, 'Costs', {
      partitionKey: { name: 'pk', type: AttributeType.STRING },
      sortKey: { name: 'sk', type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      timeToLiveAttribute: 'expiresAt',
      removalPolicy: RemovalPolicy.RETAIN,
    });

    const lambdaCode = (name: string) =>
      lambda.Code.fromAsset(path.resolve(__dirname, '..', '..', 'lambdas', name), {
        exclude: ['tests', '**/__pycache__', '.pytest_cache', '*.md', '.venv', '.DS_Store'],
      });

    const collectorFn = new lambda.Function(this, 'CollectorFn', {
      runtime: lambda.Runtime.PYTHON_3_13,
      handler: 'handler.handler',
      code: lambdaCode('collector'),
      timeout: Duration.minutes(2), // room for a backfill of a few months
      environment: { TABLE_NAME: table.tableName },
      description: 'Queries Cost Explorer daily and stores the cost per service and region',
    });
    table.grantWriteData(collectorFn);
    collectorFn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['dynamodb:Query'],
      resources: [table.tableArn],
    }));
    collectorFn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['ce:GetCostAndUsage'],
      resources: ['*'],
    }));
    new events.Rule(this, 'CollectorDailyRule', {
      schedule: events.Schedule.cron({ minute: '0', hour: '2' }),
      targets: [new targets.LambdaFunction(collectorFn)],
    });

    const reporterFn = new lambda.Function(this, 'ReporterFn', {
      runtime: lambda.Runtime.PYTHON_3_13,
      handler: 'handler.handler',
      code: lambdaCode('reporter'),
      timeout: Duration.seconds(60),
      environment: {
        TABLE_NAME: table.tableName,
        SES_REGION: this.region,
        SES_SENDER: config.sender,
        SES_RECIPIENTS: config.recipients.join(','),
        TOP_N: String(config.topN),
      },
      description: 'Weekly reporter: aggregates last 7 days and emails via SES',
    });
    table.grantReadData(reporterFn);

    // Send only as the configured sender. A condition rather than identity ARNs: in the SES sandbox the
    // recipients' identities are authorised too, so an ARN list would have to track every recipient.
    reporterFn.addToRolePolicy(new iam.PolicyStatement({
      actions: ['ses:SendEmail'],
      resources: ['*'],
      conditions: { StringEquals: { 'ses:FromAddress': config.sender } },
    }));
    new events.Rule(this, 'ReporterWeeklyRule', {
      schedule: events.Schedule.cron({ minute: '0', hour: String(config.reportHourUtc), weekDay: 'MON' }),
      targets: [new targets.LambdaFunction(reporterFn)],
    });

    const alarmTopic = new sns.Topic(this, 'AlarmTopic', { displayName: 'DriftSpend alarms' });
    for (const address of config.recipients) {
      alarmTopic.addSubscription(new subscriptions.EmailSubscription(address));
    }
    for (const [id, name, fn] of [
      ['CollectorErrors', 'collector', collectorFn],
      ['ReporterErrors', 'reporter', reporterFn],
    ] as const) {
      new cloudwatch.Alarm(this, id, {
        alarmName: `${this.stackName} ${name} failed`,
        alarmDescription: `${fn.node.id} failed. Its CloudWatch logs say why.`,
        metric: fn.metricErrors({ period: Duration.hours(1), statistic: 'Sum' }),
        threshold: 1,
        evaluationPeriods: 1,
        comparisonOperator: cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
        treatMissingData: cloudwatch.TreatMissingData.NOT_BREACHING,
      }).addAlarmAction(new cwActions.SnsAction(alarmTopic));
    }

    new CfnOutput(this, 'CollectorLambdaName', { value: collectorFn.functionName });
    new CfnOutput(this, 'CollectorLambdaArn', { value: collectorFn.functionArn });
    new CfnOutput(this, 'ReporterLambdaName', { value: reporterFn.functionName });
    new CfnOutput(this, 'ReporterLambdaArn', { value: reporterFn.functionArn });
  }
}
