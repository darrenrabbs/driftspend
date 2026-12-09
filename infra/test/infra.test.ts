import { App } from 'aws-cdk-lib';
import { Template } from 'aws-cdk-lib/assertions';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { loadConfig } from '../lib/config';
import { InfraStack } from '../lib/infra-stack';

const config = {
  sender: 'reports@example.com', recipients: ['one@example.com', 'two@example.com'], topN: 5, reportHourUtc: 9,
};
const resources = (type?: string, stackName = 'InfraStack'): [string, any][] =>
  Object.entries(Template.fromStack(new InfraStack(new App(), stackName, { config })).toJSON().Resources as object)
    .filter(([, r]) => !type || r.Type === type);
const only = (type: string, prefix: string) => resources(type).find(([id]) => id.startsWith(prefix))!;
const fnId = (fn: string) => only('AWS::Lambda::Function', fn)[0];
const newTable = only('AWS::DynamoDB::Table', 'Costs')[0];
const statements = (fn: string) => only('AWS::IAM::Policy', `${fn}ServiceRole`)[1].Properties.PolicyDocument.Statement;
const actions = (fn: string): string[] => statements(fn).flatMap((s: any) => [].concat(s.Action));

describe('configuration', () => {
  const missing = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'driftspend-')), 'missing.json');
  const node = (context = {}) => new App({ context }).node;

  test('synth fails without it, saying what to set and where', () => {
    expect(() => loadConfig(node(), missing)).toThrow(/sender.*recipients.*driftspend\.json.*-c sender=/s);
    expect(() => loadConfig(node({ sender: 'nope', recipients: 'a@example.com' }), missing)).toThrow(/not an email/);
  });

  test('context overrides the file, key by key', () => {
    const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'driftspend-')), 'driftspend.json');
    fs.writeFileSync(file, JSON.stringify({ sender: 'file@example.com', recipients: ['file@example.com'], topN: 3 }));
    expect(loadConfig(node({ sender: 'context@example.com' }), file))
      .toEqual({ sender: 'context@example.com', recipients: ['file@example.com'], topN: 3, reportHourUtc: 9 });
  });
});

test('the template has no physical names at all', () => {
  const all = resources();
  const notNames = ['AlarmName', 'MetricName', 'PolicyName', 'DisplayName'];  // alarm names: checked below
  expect(all.flatMap(([id, r]) => Object.entries(r.Properties ?? {})
    .filter(([k, v]) => k.endsWith('Name') && typeof v === 'string' && !notNames.includes(k))
    .map(([k, v]) => `${id}.${k} = ${v}`))).toEqual([]);
  expect(all.filter(([, r]) => /^AWS::(SSM|SES|ApiGateway)/.test(r.Type))).toEqual([]);
  expect(all.flatMap(([, r]) => r.Properties?.Tags ?? []).filter((t: any) => t.Key !== 'Project')).toEqual([]);
  expect(resources('AWS::CloudWatch::Alarm', 'Copy').map(([, a]) => a.Properties.AlarmName).sort())
    .toEqual(['Copy collector failed', 'Copy reporter failed']);
});

test('the cost table is retained', () => {
  const [[id, table], ...others] = resources('AWS::DynamoDB::Table');
  expect([id, others]).toEqual([newTable, []]);
  expect([table.DeletionPolicy, table.UpdateReplacePolicy]).toEqual(['Retain', 'Retain']);
  // A different key schema would make CloudFormation replace the live table.
  expect(table.Properties).toMatchObject({ BillingMode: 'PAY_PER_REQUEST',
    KeySchema: [{ AttributeName: 'pk', KeyType: 'HASH' }, { AttributeName: 'sk', KeyType: 'RANGE' }],
    TimeToLiveSpecification: { AttributeName: 'expiresAt', Enabled: true } });
});

test('the collector writes, queries and calls Cost Explorer; SES is limited to the sender', () => {
  expect(actions('CollectorFn').sort()).toEqual(['ce:GetCostAndUsage', 'dynamodb:BatchWriteItem', 'dynamodb:DeleteItem',
    'dynamodb:DescribeTable', 'dynamodb:PutItem', 'dynamodb:Query', 'dynamodb:UpdateItem']);
  expect(actions('ReporterFn').filter(a => !a.startsWith('dynamodb:'))).toEqual(['ses:SendEmail']);
  expect(actions('ReporterFn').filter(a => /^dynamodb:(Put|Update|Delete|BatchWrite)/.test(a))).toEqual([]);
  expect(statements('ReporterFn').find((s: any) => s.Action === 'ses:SendEmail')).toEqual({ Action: 'ses:SendEmail',
    Effect: 'Allow', Resource: '*', Condition: { StringEquals: { 'ses:FromAddress': config.sender } } });
  for (const fn of ['CollectorFn', 'ReporterFn']) {
    for (const s of statements(fn).filter((s: any) => String(s.Action).includes('dynamodb'))) {
      expect([].concat(s.Resource)).toEqual([{ 'Fn::GetAtt': [newTable, 'Arn'] }]);
    }
  }
});

test('the functions get the configuration and run on schedule', () => {
  const env = (fn: string) => only('AWS::Lambda::Function', fn)[1].Properties.Environment.Variables;
  expect(env('CollectorFn')).toEqual({ TABLE_NAME: { Ref: newTable } });
  expect(env('ReporterFn')).toEqual({ TABLE_NAME: { Ref: newTable }, SES_REGION: { Ref: 'AWS::Region' },
    SES_SENDER: config.sender, SES_RECIPIENTS: 'one@example.com,two@example.com', TOP_N: '5' });
  expect(resources('AWS::Lambda::Function').map(([, f]) => f.Properties.Runtime)).toEqual(['python3.13', 'python3.13']);
  expect(resources('AWS::Events::Rule')
    .map(([, { Properties: r }]) => [r.ScheduleExpression, r.State, r.Targets[0].Arn]))
    .toEqual([['cron(0 2 * * ? *)', 'ENABLED', { 'Fn::GetAtt': [fnId('CollectorFn'), 'Arn'] }],
      ['cron(0 9 ? * MON *)', 'ENABLED', { 'Fn::GetAtt': [fnId('ReporterFn'), 'Arn'] }]]);
});

test("either function's errors email every recipient", () => {
  const topic = { Ref: only('AWS::SNS::Topic', 'AlarmTopic')[0] };
  expect(resources('AWS::CloudWatch::Alarm').map(([, { Properties: a }]) =>
    [a.MetricName, a.Dimensions[0].Value, a.Threshold, a.AlarmActions]))
    .toEqual(['CollectorFn', 'ReporterFn'].map(fn => ['Errors', { Ref: fnId(fn) }, 1, [topic]]));
  expect(resources('AWS::SNS::Subscription').map(([, { Properties: s }]) => [s.Protocol, s.Endpoint, s.TopicArn]))
    .toEqual(config.recipients.map(r => ['email', r, topic]));
});
