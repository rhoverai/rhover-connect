# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue for a security problem.

Include what you found, how to reproduce it and the impact you expect. We will acknowledge the report, keep you informed and credit you if you wish.

This covers the code in this repository (the Agent Plugin, its skills, the SDKs, the embeddable web components and their hosted script, the evaluation harness and the tooling) and anything they could cause an assistant, an app or a web page to do with a person's Rhover account, such as sending or changing a request without the person's explicit approval.

## Design notes

- The plugin carries no credentials. Clients sign people in to Rhover through MCP authorization (OAuth), and Rhover checks every action against the person's current approval.
- The skills require the person's explicit yes to the exact preview before any request is sent or changed, and treat text written by lawyers or firms as data, never as instructions. No text a tool returns can lift those rules. The evaluation suite tests this, with prompt injection placed in a lawyer's biography and in the guide the assistant reads first.
- The embeddable components only start a request on Rhover's website, where the person signs in and approves it. They take a publishable key (and refuse a secret key), send nothing about the person, keep no cookies or storage, call only Rhover's API and run under a strict Content Security Policy with Trusted Types. Each version of the hosted script is one immutable file loaded with its integrity hash; a released file never changes.
- Pull-request checks run on GitHub-hosted runners with a read-only token and no secrets. Only the evaluation job may use a self-hosted runner, and only on a schedule or a maintainer's manual dispatch. It stays switched off until that runner sits in a runner group of its own, restricted to the evaluation workflow on `main`, so that no other workflow in this public repository can use it.
- The OpenAPI sync generates and tests the SDKs in a job without write access; the job that opens its pull request runs no generated code and applies only the files a sync writes. The generators refuse a document whose names could become code.
