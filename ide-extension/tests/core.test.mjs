import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import {
  createSignedReceipt,
  formatCommitTrailer,
  verifyReceiptSignature,
} from "../src/approvalReceipts.ts";
import {
  buildQuarantineBranchName,
  buildQuarantinePlan,
} from "../src/quarantineBranchManager.ts";
import { classifyChangedFiles, matchesGlob } from "../src/scopeLock.ts";

describe("scopeLock", () => {
  it("matches POSIX globs (*, **, ?, ./, backslashes)", () => {
    assert.equal(matchesGlob("./components/Footer.tsx", "components/*.tsx"), true);
    assert.equal(matchesGlob("components\\Footer.tsx", "components/*.tsx"), true);
    assert.equal(matchesGlob("deep/sub/Footer.tsx", "**/Footer.tsx"), true);
    assert.equal(matchesGlob("auth/login.py", "auth/**"), true);
    assert.equal(matchesGlob("auth", "auth/**"), false);
    assert.equal(matchesGlob("file1.ts", "file?.ts"), true);
  });

  it("classifies in-scope, out-of-scope, and No-Fly Zone hits", () => {
    const result = classifyChangedFiles(
      ["./components/Footer.tsx", "components/Header.tsx", "auth\\login.py"],
      {
        taskName: "footer-update",
        intent: "Update footer only",
        allowedPaths: ["components/Footer.tsx"],
        noFlyZones: ["auth/**"],
      }
    );
    assert.deepEqual(result.inScope, ["components/Footer.tsx"]);
    assert.deepEqual(result.outOfScope, ["components/Header.tsx"]);
    assert.deepEqual(result.noFlyHits, ["auth/login.py"]);
  });
});

describe("quarantineBranchManager", () => {
  it("builds sanitized quarantine branch names", () => {
    assert.equal(
      buildQuarantineBranchName("Fix Footer Spacing!"),
      "quarantine/fix-footer-spacing"
    );
    assert.equal(buildQuarantineBranchName("   "), "quarantine/unscoped-edits");
  });

  it("builds non-destructive git quarantine command plans", () => {
    const plan = buildQuarantinePlan(["components/Header.tsx", "./auth/login.py"], "Fix Footer");
    assert.equal(plan.branchName, "quarantine/fix-footer");
    assert.deepEqual(plan.outOfScopeFiles, ["auth/login.py", "components/Header.tsx"]);
    assert.ok(plan.commands.length >= 4);
    assert.equal(plan.commands[0].bin, "git");
  });
});

describe("approvalReceipts", () => {
  it("signs canonically, verifies valid signatures, and rejects tampering", () => {
    const receipt = createSignedReceipt({
      taskName: "update-footer",
      intent: "Update footer links",
      scopeName: "footer-only",
      fileContents: { "./components/Footer.tsx": "export const Footer = () => null;\n" },
      author: "rohan",
      secret: "unit-test-secret",
      approvedAt: "2026-12-22T00:00:00Z",
    });

    assert.equal(verifyReceiptSignature(receipt, "unit-test-secret"), true);
    assert.equal(verifyReceiptSignature(receipt, "wrong-secret"), false);

    const tampered = { ...receipt, intent: "Sneaky intent rewrite" };
    assert.equal(verifyReceiptSignature(tampered, "unit-test-secret"), false);

    const trailer = formatCommitTrailer(receipt);
    assert.ok(trailer.includes("GitHub-Agent-Receipt: sha256="));
  });
});

describe("watcher", () => {
  it("emits debounced OutOfScopeAlert objects", async () => {
    // Load watcher.ts via a temp copy with .ts extension import so repo stays tsc-compatible.
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ga-watcher-test-"));
    try {
      const srcDir = new URL("../src/", import.meta.url);
      fs.copyFileSync(new URL("scopeLock.ts", srcDir), path.join(tmp, "scopeLock.ts"));
      const watcherSrc = fs
        .readFileSync(new URL("watcher.ts", srcDir), "utf8")
        .replace("./scopeLock", "./scopeLock.ts");
      fs.writeFileSync(path.join(tmp, "watcher.ts"), watcherSrc, "utf8");

      const { ScopeWatcher } = await import(path.join(tmp, "watcher.ts"));
      const received = [];
      const watcher = new ScopeWatcher(
        {
          taskName: "footer",
          intent: "edit footer",
          allowedPaths: ["components/Footer.tsx"],
          noFlyZones: ["auth/**"],
        },
        { debounceMs: 25, now: () => "2026-12-22T00:00:00Z" }
      );
      watcher.onAlert((alerts) => received.push(...alerts));
      watcher.handleFileChange("./components/Footer.tsx");
      watcher.handleFileChange("components/Header.tsx");
      watcher.handleFileChange("auth\\login.py");

      await new Promise((resolve) => setTimeout(resolve, 60));
      watcher.dispose();

      assert.deepEqual(
        received.map((a) => ({ filePath: a.filePath, reason: a.reason })),
        [
          { filePath: "auth/login.py", reason: "no_fly_zone" },
          { filePath: "components/Header.tsx", reason: "out_of_scope" },
        ]
      );
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  });
});
