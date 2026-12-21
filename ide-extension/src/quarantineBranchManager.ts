/**
 * Quarantine Branch Manager — builds non-destructive git plans to isolate
 * out-of-scope edits onto a `quarantine/<slug>` branch.
 * Zero direct `vscode` imports so this module runs cleanly in Node/TS tests.
 */

import { execFileSync } from "node:child_process";

export interface GitCommandSpec {
  bin: "git";
  args: string[];
  description: string;
}

export interface QuarantinePlan {
  branchName: string;
  outOfScopeFiles: string[];
  patchFile: string;
  commands: GitCommandSpec[];
}

export interface QuarantineExecutionResult {
  branchName: string;
  executed: string[];
  patchOutput: string;
}

function normalizePosix(filepath: string): string {
  let normalized = filepath.trim().replace(/\\/g, "/");
  while (normalized.startsWith("./")) {
    normalized = normalized.slice(2);
  }
  return normalized;
}

/**
 * Convert an arbitrary task name into a sanitized `quarantine/<slug>` branch name.
 */
export function buildQuarantineBranchName(taskName: string): string {
  const slug = taskName
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);

  return `quarantine/${slug || "unscoped-edits"}`;
}

/**
 * Build a non-destructive sequence of git commands to save out-of-scope edits
 * to a quarantine branch/patch while keeping the current working branch clean.
 */
export function buildQuarantinePlan(
  outOfScopeFiles: string[],
  taskName: string
): QuarantinePlan {
  const branchName = buildQuarantineBranchName(taskName);
  const slug = branchName.slice("quarantine/".length);
  const normalizedFiles = Array.from(
    new Set(outOfScopeFiles.map(normalizePosix).filter(Boolean))
  ).sort();
  const patchFile = `.github-agent/quarantine-${slug}.patch`;

  if (normalizedFiles.length === 0) {
    return {
      branchName,
      outOfScopeFiles: [],
      patchFile,
      commands: [],
    };
  }

  const commands: GitCommandSpec[] = [
    {
      bin: "git",
      args: ["diff", "--binary", "--output", patchFile, "--", ...normalizedFiles],
      description: `Save diff patch for out-of-scope files to ${patchFile}`,
    },
    {
      bin: "git",
      args: ["checkout", "-B", branchName],
      description: `Create or reset quarantine branch ${branchName}`,
    },
    {
      bin: "git",
      args: ["add", "--", ...normalizedFiles],
      description: "Stage only out-of-scope files on the quarantine branch",
    },
    {
      bin: "git",
      args: ["commit", "-m", `chore(quarantine): isolate out-of-scope edits for ${slug}`],
      description: "Commit out-of-scope edits safely on the quarantine branch",
    },
    {
      bin: "git",
      args: ["checkout", "-"],
      description: "Return to the previous working branch",
    },
  ];

  return {
    branchName,
    outOfScopeFiles: normalizedFiles,
    patchFile,
    commands,
  };
}

/**
 * Execute a quarantine plan using `execFileSync` (safe argument arrays, no shell).
 */
export function executeQuarantinePlan(
  plan: QuarantinePlan,
  cwd: string
): QuarantineExecutionResult {
  const executed: string[] = [];
  let patchOutput = "";

  for (const cmd of plan.commands) {
    const out = execFileSync(cmd.bin, cmd.args, {
      cwd,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    executed.push(`${cmd.bin} ${cmd.args.join(" ")}`);
    if (cmd.args[0] === "diff") {
      patchOutput = out;
    }
  }

  return {
    branchName: plan.branchName,
    executed,
    patchOutput,
  };
}
