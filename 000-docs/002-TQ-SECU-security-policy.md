# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 0.1.x   | :white_check_mark: |

Include the installed version or Git commit when reporting an issue on any version. [Project releases](https://github.com/jeremylongshore/cad-ai-agent/releases)

## Reporting a Vulnerability

If you discover a security vulnerability, please report it responsibly:

1. **Do not** open a public GitHub issue.
2. Use the public email on the [maintainer profile](https://github.com/jeremylongshore) to send these details privately.
   - Description of the vulnerability
   - Steps to reproduce
   - Potential impact
3. Allow up to 72 hours for initial response.

## Security Design Principles

The deterministic CLI reads and processes files on the machine running the command. The local browser sends uploads to its loopback API. Its development identity is intended for a single user on that machine. [Local browser setup](../README.md#run-the-browser-app-locally)

A team deployment sends uploads to the operator’s API. The shared configuration uses Firebase Authentication, Firestore user records and the configured Google Cloud Storage bucket for documents. Enabling an external LLM provider sends the configured request context to that provider. [Team deployment](../README.md#host-the-browser-app-for-a-team)

The edit planner returns structured operations. The application validates them, enforces protected layers and writes the result to a new drawing.

## Dependency Security

Pull requests targeting `main` run Bandit on Python source, pip-audit on the development dependencies, and Trivy on the backend container configuration and the repository. The workflow records the scan thresholds and exclusions. [Security workflow](../.github/workflows/security.yml)
