import * as fs from 'fs';
import * as path from 'path';
import { Node } from 'constructs';

export interface DriftSpendConfig {
  sender: string;
  recipients: string[];
  topN: number;
  reportHourUtc: number;
}

export const CONFIG_FILE = path.resolve(__dirname, '..', '..', 'driftspend.json');

const EMAIL = /^[^@\s,]+@[^@\s,]+\.[^@\s,]+$/;

const HOW_TO_SET =
  'Set sender and recipients in driftspend.json at the repo root (copy driftspend.example.json), ' +
  'or pass them as context: -c sender=you@example.com -c recipients=you@example.com,team@example.com';

/** Reads the configuration from CDK context and driftspend.json; context wins. Throws if it is incomplete. */
export function loadConfig(node: Node, file: string = CONFIG_FILE): DriftSpendConfig {
  const fromFile = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
  const value = (key: string) => node.tryGetContext(key) ?? fromFile[key];

  const sender = String(value('sender') ?? '').trim();
  const recipientsValue = value('recipients') ?? '';
  const recipients = (Array.isArray(recipientsValue) ? recipientsValue : String(recipientsValue).split(','))
    .map((r: unknown) => String(r).trim())
    .filter(Boolean);
  const number = (key: string, fallback: number) => {
    const v = value(key);
    return v === undefined ? fallback : String(v).trim() === '' ? NaN : Number(v);
  };
  const topN = number('topN', 5);
  const reportHourUtc = number('reportHourUtc', 9);

  const problems: string[] = [];
  if (!EMAIL.test(sender)) problems.push(sender ? `sender "${sender}" is not an email address` : 'sender is missing');
  if (recipients.length === 0) problems.push('recipients is missing');
  for (const r of recipients.filter(r => !EMAIL.test(r))) problems.push(`recipient "${r}" is not an email address`);
  if (!Number.isInteger(topN) || topN < 1) problems.push('topN must be a whole number of 1 or more');
  if (!Number.isInteger(reportHourUtc) || reportHourUtc < 0 || reportHourUtc > 23) {
    problems.push('reportHourUtc must be a whole number from 0 to 23');
  }
  if (problems.length > 0) {
    throw new Error(`DriftSpend configuration: ${problems.join('; ')}. ${HOW_TO_SET}`);
  }
  return { sender, recipients, topN, reportHourUtc };
}
