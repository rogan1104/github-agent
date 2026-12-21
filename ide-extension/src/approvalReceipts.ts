/**
 * Approval Receipts — SHA-256 file hashing and HMAC-SHA256 signing compatible
 * byte-for-byte with `backend/app/guardrails/receipt_verifier.py`.
 * Zero direct `vscode` imports so this module runs cleanly in Node/TS tests.
 */

import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { mkdirSync, writeFileSync } from "node:fs";
import * as path from "node:path";

export interface ApprovalReceipt {
  version: string;
  task_name: string;
  intent: string;
  scope_name: string | null;
  approved_files: Record<string, string>;
  approved_at: string;
  author: string;
  signature: string;
}

export interface CreateSignedReceiptOptions {
  taskName: string;
  intent: string;
  scopeName?: string | null;
  fileContents: Record<string, string | Buffer>;
  author: string;
  secret: string;
  approvedAt?: string;
  version?: string;
}

function normalizePosix(filepath: string): string {
  let normalized = filepath.trim().replace(/\\/g, "/");
  while (normalized.startsWith("./")) {
    normalized = normalized.slice(2);
  }
  while (normalized.includes("//")) {
    normalized = normalized.replace(/\/\//g, "/");
  }
  return normalized;
}

/**
 * Recursively sort plain object keys lexicographically to match Python's
 * `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
 */
function sortKeysRecursive(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(sortKeysRecursive);
  }
  if (value !== null && typeof value === "object") {
    const record = value as Record<string, unknown>;
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(record).sort()) {
      sorted[key] = sortKeysRecursive(record[key]);
    }
    return sorted;
  }
  return value;
}

/**
 * Compute lowercase SHA-256 hex digest of file content.
 */
export function computeFileSha256(content: string | Buffer): string {
  return createHash("sha256").update(content).digest("hex");
}

/**
 * Serialize a receipt object into canonical compact sorted-keys JSON (UTF-8),
 * excluding the top-level `signature` field.
 */
export function canonicalReceiptPayload(
  receipt: Omit<ApprovalReceipt, "signature"> & { signature?: string }
): string {
  const unsigned: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(receipt)) {
    if (key !== "signature") {
      unsigned[key] = value;
    }
  }
  return JSON.stringify(sortKeysRecursive(unsigned));
}

/**
 * Compute the `sha256=<hex>` HMAC-SHA256 signature for an approval receipt.
 */
export function computeReceiptSignature(
  receipt: Omit<ApprovalReceipt, "signature"> & { signature?: string },
  secret: string
): string {
  if (!secret) {
    throw new Error("Receipt signing secret must not be empty.");
  }
  const canonical = canonicalReceiptPayload(receipt);
  const hex = createHmac("sha256", secret).update(canonical, "utf8").digest("hex");
  return `sha256=${hex}`;
}

/**
 * Return a normalized, signed copy of an ApprovalReceipt.
 */
export function signReceipt(
  receipt: Omit<ApprovalReceipt, "signature"> & { signature?: string },
  secret: string
): ApprovalReceipt {
  const approvedFiles: Record<string, string> = {};
  for (const [rawPath, digest] of Object.entries(receipt.approved_files)) {
    approvedFiles[normalizePosix(rawPath)] = digest.toLowerCase();
  }

  const unsigned: ApprovalReceipt = {
    version: receipt.version,
    task_name: receipt.task_name,
    intent: receipt.intent,
    scope_name: receipt.scope_name ?? null,
    approved_files: approvedFiles,
    approved_at: receipt.approved_at,
    author: receipt.author,
    signature: "",
  };

  unsigned.signature = computeReceiptSignature(unsigned, secret);
  return unsigned;
}

/**
 * Verify an ApprovalReceipt HMAC-SHA256 signature using constant-time comparison.
 */
export function verifyReceiptSignature(receipt: ApprovalReceipt, secret: string): boolean {
  if (!secret || !receipt.signature || !receipt.signature.startsWith("sha256=")) {
    return false;
  }
  const expected = computeReceiptSignature(receipt, secret);
  const expectedBuf = Buffer.from(expected, "utf8");
  const actualBuf = Buffer.from(receipt.signature.trim(), "utf8");
  if (expectedBuf.length !== actualBuf.length) {
    return false;
  }
  return timingSafeEqual(expectedBuf, actualBuf);
}

/**
 * Hash provided file contents and produce a signed ApprovalReceipt.
 */
export function createSignedReceipt(options: CreateSignedReceiptOptions): ApprovalReceipt {
  const approvedFiles: Record<string, string> = {};
  for (const [rawPath, content] of Object.entries(options.fileContents)) {
    approvedFiles[normalizePosix(rawPath)] = computeFileSha256(content);
  }

  return signReceipt(
    {
      version: options.version ?? "1.0",
      task_name: options.taskName,
      intent: options.intent,
      scope_name: options.scopeName ?? null,
      approved_files: approvedFiles,
      approved_at: options.approvedAt ?? new Date().toISOString(),
      author: options.author,
    },
    options.secret
  );
}

/**
 * Format signed receipt metadata as git commit trailers.
 */
export function formatCommitTrailer(receipt: ApprovalReceipt): string {
  const lines = [
    `GitHub-Agent-Task: ${receipt.task_name}`,
    `GitHub-Agent-Scope: ${receipt.scope_name ?? "none"}`,
    `GitHub-Agent-Approved-At: ${receipt.approved_at}`,
    `GitHub-Agent-Receipt: ${receipt.signature}`,
  ];
  return lines.join("\n");
}

/**
 * Persist a signed receipt JSON file (defaults to `.github-agent/receipt.json`).
 */
export function writeReceiptFile(
  repoRoot: string,
  receipt: ApprovalReceipt,
  relativePath = ".github-agent/receipt.json"
): string {
  const targetPath = path.join(repoRoot, relativePath);
  mkdirSync(path.dirname(targetPath), { recursive: true });
  writeFileSync(targetPath, `${JSON.stringify(receipt, null, 2)}\n`, "utf8");
  return targetPath;
}
