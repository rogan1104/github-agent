/**
 * Scope Watcher — debounced out-of-scope and No-Fly Zone change detector.
 * Zero direct `vscode` imports so this module runs cleanly in Node/TS tests.
 */

import { classifyChangedFiles, normalizePath, type ScopeLockConfig } from "./scopeLock";

export type AlertReason = "out_of_scope" | "no_fly_zone";

export interface OutOfScopeAlert {
  filePath: string;
  reason: AlertReason;
  timestamp: string;
}

export type AlertListener = (alerts: OutOfScopeAlert[]) => void;

export interface ScopeWatcherOptions {
  debounceMs?: number;
  now?: () => string;
}

export class ScopeWatcher {
  private lock: ScopeLockConfig;
  private readonly debounceMs: number;
  private readonly now: () => string;
  private readonly listeners: Set<AlertListener> = new Set();
  private readonly pendingFiles: Set<string> = new Set();
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor(lock: ScopeLockConfig, options: ScopeWatcherOptions = {}) {
    this.lock = lock;
    this.debounceMs = options.debounceMs ?? 150;
    this.now = options.now ?? (() => new Date().toISOString());
  }

  public onAlert(listener: AlertListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  public updateLock(lock: ScopeLockConfig): void {
    this.lock = lock;
  }

  public getLock(): ScopeLockConfig {
    return this.lock;
  }

  public handleFileChange(filePath: string): void {
    const normalized = normalizePath(filePath);
    if (!normalized) {
      return;
    }
    this.pendingFiles.add(normalized);

    if (this.timer !== null) {
      clearTimeout(this.timer);
    }
    this.timer = setTimeout(() => {
      this.flush();
    }, this.debounceMs);
  }

  /**
   * Immediately evaluate all queued file changes and notify listeners.
   */
  public flush(): OutOfScopeAlert[] {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }

    if (this.pendingFiles.size === 0) {
      return [];
    }

    const batch = Array.from(this.pendingFiles).sort();
    this.pendingFiles.clear();

    const classification = classifyChangedFiles(batch, this.lock);
    const timestamp = this.now();
    const alerts: OutOfScopeAlert[] = [];

    for (const filePath of classification.noFlyHits) {
      alerts.push({ filePath, reason: "no_fly_zone", timestamp });
    }
    for (const filePath of classification.outOfScope) {
      alerts.push({ filePath, reason: "out_of_scope", timestamp });
    }

    if (alerts.length > 0) {
      for (const listener of this.listeners) {
        listener(alerts);
      }
    }

    return alerts;
  }

  public dispose(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.pendingFiles.clear();
    this.listeners.clear();
  }
}
