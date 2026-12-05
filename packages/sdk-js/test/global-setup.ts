// Starts the repository's mock of Rhover's API (built from the vendored
// OpenAPI document, the same mock the Python SDK's tests use) for the whole
// run, and hands its URL to the tests.
import { type ChildProcess, spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import type { TestProject } from "vitest/node";

const repo = fileURLToPath(new URL("../../..", import.meta.url));
let mock: ChildProcess | undefined;

declare module "vitest" {
  export interface ProvidedContext {
    mockUrl: string;
  }
}

export async function setup(project: TestProject): Promise<void> {
  mock = spawn("uv", ["run", "--frozen", "rc-sdk", "mock", "--port", "0"], {
    cwd: repo,
    stdio: ["ignore", "pipe", "inherit"],
  });
  const url = await new Promise<string>((resolve, reject) => {
    const lines = createInterface({ input: mock?.stdout as NonNullable<ChildProcess["stdout"]> });
    const timer = setTimeout(() => reject(new Error("the mock did not start within 60 s")), 60_000);
    lines.on("line", (line) => {
      const match = /^listening (http:\/\/\S+)$/.exec(line);
      if (match?.[1]) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
    mock?.on("exit", (code) => reject(new Error(`the mock exited (${code}) before listening`)));
  });
  project.provide("mockUrl", url);
}

export async function teardown(): Promise<void> {
  mock?.kill();
}
