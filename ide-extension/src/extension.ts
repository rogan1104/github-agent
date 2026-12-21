/**
 * VS Code / Cursor Extension Entrypoint for GitHub Agent.
 * All `vscode` API usage is isolated here so core guardrail modules remain
 * pure and testable in Node/TypeScript.
 */

import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";

import {
  createSignedReceipt,
  formatCommitTrailer,
  writeReceiptFile,
} from "./approvalReceipts";
import {
  buildQuarantinePlan,
  executeQuarantinePlan,
} from "./quarantineBranchManager";
import {
  classifyChangedFiles,
  normalizePath,
  type ScopeLockConfig,
} from "./scopeLock";
import { ScopeWatcher, type OutOfScopeAlert } from "./watcher";

const DEFAULT_NO_FLY_ZONES = ["auth/**", ".env*", "Dockerfile", ".github/workflows/**"];

let activeLock: ScopeLockConfig | null = null;
let watcher: ScopeWatcher | null = null;
let statusBarItem: vscode.StatusBarItem | null = null;
let recentAlerts: OutOfScopeAlert[] = [];
const touchedFiles: Set<string> = new Set();

function getWorkspaceRoot(): string | null {
  const folder = vscode.workspace.workspaceFolders?.[0];
  return folder ? folder.uri.fsPath : null;
}

function updateStatusBar(): void {
  if (!statusBarItem) {
    return;
  }
  if (!activeLock) {
    statusBarItem.text = "$(shield) Agent: Unlocked";
    statusBarItem.tooltip = "No active GitHub Agent Scope Lock";
  } else if (recentAlerts.length > 0) {
    statusBarItem.text = `$(warning) Agent: ${activeLock.taskName} (${recentAlerts.length} alert${recentAlerts.length === 1 ? "" : "s"})`;
    statusBarItem.tooltip = `Intent: ${activeLock.intent}`;
  } else {
    statusBarItem.text = `$(lock) Agent: ${activeLock.taskName}`;
    statusBarItem.tooltip = `Allowed: ${activeLock.allowedPaths.join(", ")}`;
  }
  statusBarItem.show();
}

function ensureWatcher(lock: ScopeLockConfig): void {
  if (watcher) {
    watcher.updateLock(lock);
    return;
  }
  watcher = new ScopeWatcher(lock, { debounceMs: 150 });
  watcher.onAlert((alerts) => {
    recentAlerts = [...recentAlerts, ...alerts].slice(-50);
    updateStatusBar();
    const summary = alerts
      .map((a) => `${a.filePath} (${a.reason === "no_fly_zone" ? "No-Fly Zone" : "Out of Scope"})`)
      .join(", ");
    void vscode.window.showWarningMessage(`GitHub Agent guardrail alert: ${summary}`);
  });
}

export function activate(context: vscode.ExtensionContext): void {
  statusBarItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  statusBarItem.command = "githubAgent.showStatus";
  context.subscriptions.push(statusBarItem);
  updateStatusBar();

  const fileWatcher = vscode.workspace.createFileSystemWatcher("**/*");
  const recordUri = (uri: vscode.Uri): void => {
    const root = getWorkspaceRoot();
    if (!root) {
      return;
    }
    const rel = normalizePath(path.relative(root, uri.fsPath));
    if (!rel || rel.startsWith(".git/") || rel.startsWith(".github-agent/")) {
      return;
    }
    touchedFiles.add(rel);
    watcher?.handleFileChange(rel);
  };
  context.subscriptions.push(
    fileWatcher.onDidChange(recordUri),
    fileWatcher.onDidCreate(recordUri),
    fileWatcher
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("githubAgent.startScopeLock", async () => {
      const taskName = await vscode.window.showInputBox({
        prompt: "Enter task name for Scope Lock",
        placeHolder: "e.g., update-footer",
      });
      if (!taskName) {
        return;
      }
      const intent = await vscode.window.showInputBox({
        prompt: "Describe the intent for this task (Intent-to-Diff note)",
        placeHolder: "e.g., Adjust footer spacing only",
      });
      if (!intent) {
        return;
      }
      const rawPaths = await vscode.window.showInputBox({
        prompt: "Allowed path globs (comma-separated)",
        placeHolder: "e.g., ui/footer.tsx, src/components/Footer.tsx",
      });
      if (!rawPaths) {
        return;
      }
      const allowedPaths = rawPaths
        .split(",")
        .map((p) => p.trim())
        .filter(Boolean);

      activeLock = {
        taskName: taskName.trim(),
        scopeName: taskName.trim(),
        intent: intent.trim(),
        allowedPaths,
        noFlyZones: DEFAULT_NO_FLY_ZONES,
      };
      recentAlerts = [];
      touchedFiles.clear();
      ensureWatcher(activeLock);
      updateStatusBar();
      void vscode.window.showInformationMessage(
        `GitHub Agent Scope Lock enabled for '${activeLock.taskName}' (${allowedPaths.join(", ")}).`
      );
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("githubAgent.approveAndSign", async () => {
      const root = getWorkspaceRoot();
      if (!root || !activeLock) {
        void vscode.window.showErrorMessage("Start a GitHub Agent Scope Lock before signing.");
        return;
      }
      const secret = await vscode.window.showInputBox({
        prompt: "Enter HMAC signing secret (or set GITHUB_AGENT_RECEIPT_SECRET)",
        password: true,
        value: process.env.GITHUB_AGENT_RECEIPT_SECRET ?? "",
      });
      if (!secret) {
        return;
      }

      const classification = classifyChangedFiles(Array.from(touchedFiles), activeLock);
      const fileContents: Record<string, Buffer> = {};
      for (const relPath of classification.inScope) {
        const abs = path.join(root, relPath);
        if (fs.existsSync(abs) && fs.statSync(abs).isFile()) {
          fileContents[relPath] = fs.readFileSync(abs);
        }
      }

      const receipt = createSignedReceipt({
        taskName: activeLock.taskName,
        intent: activeLock.intent,
        scopeName: activeLock.scopeName ?? activeLock.taskName,
        fileContents,
        author: process.env.USER ?? process.env.USERNAME ?? "unknown",
        secret,
      });

      const receiptPath = writeReceiptFile(root, receipt);
      const trailer = formatCommitTrailer(receipt);
      await vscode.env.clipboard.writeText(trailer);
      void vscode.window.showInformationMessage(
        `Signed approval receipt saved to ${path.relative(root, receiptPath)}. Commit trailer copied to clipboard.`
      );
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("githubAgent.quarantineExtras", async () => {
      const root = getWorkspaceRoot();
      if (!root || !activeLock) {
        void vscode.window.showErrorMessage("Start a GitHub Agent Scope Lock first.");
        return;
      }

      const classification = classifyChangedFiles(Array.from(touchedFiles), activeLock);
      const extras = [...classification.noFlyHits, ...classification.outOfScope];
      if (extras.length === 0) {
        void vscode.window.showInformationMessage("No out-of-scope or No-Fly Zone edits to quarantine.");
        return;
      }

      const plan = buildQuarantinePlan(extras, activeLock.taskName);
      const confirm = await vscode.window.showQuickPick(["Execute Quarantine Plan", "Cancel"], {
        placeHolder: `Move ${plan.outOfScopeFiles.length} file(s) to ${plan.branchName}?`,
      });
      if (confirm !== "Execute Quarantine Plan") {
        return;
      }

      try {
        executeQuarantinePlan(plan, root);
        void vscode.window.showInformationMessage(
          `Quarantined ${plan.outOfScopeFiles.length} file(s) onto ${plan.branchName} (patch: ${plan.patchFile}).`
        );
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        void vscode.window.showErrorMessage(`Quarantine failed: ${message}`);
      }
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand("githubAgent.showStatus", () => {
      if (!activeLock) {
        void vscode.window.showInformationMessage("GitHub Agent: No active Scope Lock.");
        return;
      }
      const classification = classifyChangedFiles(Array.from(touchedFiles), activeLock);
      void vscode.window.showInformationMessage(
        `Task '${activeLock.taskName}' | In-scope: ${classification.inScope.length} | Out-of-scope: ${classification.outOfScope.length} | No-Fly hits: ${classification.noFlyHits.length}`
      );
    })
  );
}

export function deactivate(): void {
  watcher?.dispose();
  watcher = null;
}
