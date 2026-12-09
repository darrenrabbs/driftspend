# 0001 - Use CDK (TypeScript) over Terraform

**Date**: 2025-09-09

## Status

Accepted

## Context

AWS-only, serverless-heavy, solo project.

## Decision

Use **AWS CDK (TypeScript)** for infra; Python for Lambdas.

## Consequences

- Pros: faster iteration, AWS-native constructs
- Cons: AWS-centric, smaller ecosystem than Terraform
