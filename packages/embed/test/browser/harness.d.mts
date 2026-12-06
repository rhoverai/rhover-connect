export const repo: string;
export const VERSION: string;
export const SCRIPT_PATH: string;
export const PROFESSIONAL_LINK: string;
export const FIRM_LINK: string;
export interface Harness {
  sandbox: string;
  production: string;
  website: string;
  host: string;
  sandboxKey: string;
  productionKey: string;
}
export function makeKey(mode: "live" | "test", kind?: "pk" | "sk"): string;
export function hostPolicy(website: string, apis: string[]): string;
export function integrity(bytes: Uint8Array): string;
export function fill(html: string, ctx: Harness): string;
export function configure(ctx: Harness, extra?: Record<string, unknown>): Promise<void>;
export function start(): Promise<Harness & { stop(): void }>;
