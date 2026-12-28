# Security policy

## Portfolio scope

This repository is designed for local demonstration with fabricated data. It is not a production-hardened internet service.

The portfolio runner disables Bedrock, production agents, metadata-service credential discovery and private cloud integration. Never add credentials to the repository.

## Before internet deployment

Add at minimum:

- authenticated users and authorization;
- HTTPS;
- restrictive CORS;
- upload isolation, malware/content checks and durable storage controls;
- request and model rate limits;
- cloud budgets and abuse alerts;
- secret management;
- log redaction;
- dependency and container scanning;
- a legal review of every dataset.

## Reporting

Please report a vulnerability privately to the repository owner rather than opening an issue containing exploit details or credentials.
