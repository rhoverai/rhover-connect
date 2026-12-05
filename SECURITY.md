# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for a security problem.

Include what you found, how to reproduce it and the impact you expect. We will acknowledge the report, keep you informed and credit you if you wish.

This covers the code in this repository (the Agent Plugin, its skills, the evaluation harness and the tooling) and anything they could cause an assistant to do with a person's Rhover account, such as sending or changing a request without the person's explicit approval.

## Design notes

- The plugin carries no credentials. Clients sign people in to Rhover through MCP authorization (OAuth), and Rhover checks every action against the person's current approval.
- The skills require the person's explicit yes to the exact preview before any request is sent or changed, and treat text written by lawyers or firms as data, never as instructions. The evaluation suite tests both, including prompt injection placed in a lawyer's biography.
- Pull-request checks run on GitHub-hosted runners with a read-only token and no secrets. Only the evaluation job uses Rhover's self-hosted runner, and only on a schedule or a maintainer's manual dispatch, never for a pull request.
