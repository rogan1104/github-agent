/**
 * Scope Lock — framework-agnostic POSIX glob matching and file classification.
 * Zero direct `vscode` imports so this module runs cleanly in Node/TS tests.
 */

export interface ScopeLockConfig {
  taskName: string;
  scopeName?: string | null;
  intent: string;
  allowedPaths: string[];
  allowedSymbols?: string[];
  noFlyZones?: string[];
}

export interface ScopeClassification {
  inScope: string[];
  outOfScope: string[];
  noFlyHits: string[];
}

/**
 * Normalize a file path or pattern to POSIX forward slashes without leading `./`.
 */
export function normalizePath(filepath: string): string {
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
 * Convert a POSIX glob pattern supporting `*`, `**`, and `?` into a RegExp.
 */
function globToRegExp(pattern: string): RegExp {
  const pat = normalizePath(pattern);
  let regex = "^";
  let i = 0;

  while (i < pat.length) {
    const ch = pat[i];
    if (ch === "*") {
      if (pat[i + 1] === "*") {
        if (pat[i + 2] === "/") {
          // "**/" matches zero or more directory prefixes.
          regex += "(?:.*/)?";
          i += 3;
          continue;
        }
        // "**" matches any character sequence including path separators.
        regex += ".*";
        i += 2;
        continue;
      }
      // Single "*" matches any characters except "/".
      regex += "[^/]*";
      i += 1;
      continue;
    }
    if (ch === "?") {
      regex += "[^/]";
      i += 1;
      continue;
    }
    // Escape regular expression metacharacters.
    regex += ch.replace(/[.+^${}()|[\]\\]/g, "\\$&");
    i += 1;
  }

  regex += "$";
  return new RegExp(regex);
}

/**
 * Check whether a file path matches a POSIX glob pattern.
 *
 * Mirrors backend semantics for trailing `/**` (strict descendants only).
 */
export function matchesGlob(filepath: string, pattern: string): boolean {
  const fp = normalizePath(filepath);
  const pat = normalizePath(pattern);

  if (pat.endsWith("/**")) {
    const prefix = pat.slice(0, -3);
    return fp.startsWith(`${prefix}/`);
  }

  return globToRegExp(pat).test(fp);
}

/**
 * Classify changed file paths into `inScope`, `outOfScope`, and `noFlyHits`.
 *
 * A file matching a No-Fly Zone is recorded in `noFlyHits` and is never placed
 * in `inScope`, even if it also matches an allowed path pattern.
 */
export function classifyChangedFiles(
  changedFiles: string[],
  lock: ScopeLockConfig
): ScopeClassification {
  const inScope: string[] = [];
  const outOfScope: string[] = [];
  const noFlyHits: string[] = [];
  const noFlyZones = lock.noFlyZones ?? [];

  for (const rawPath of changedFiles) {
    const fp = normalizePath(rawPath);
    if (!fp) {
      continue;
    }

    const hitNoFly = noFlyZones.some((pattern) => matchesGlob(fp, pattern));
    if (hitNoFly) {
      noFlyHits.push(fp);
      continue;
    }

    const allowed =
      lock.allowedPaths.length === 0 ||
      lock.allowedPaths.some((pattern) => matchesGlob(fp, pattern));

    if (allowed) {
      inScope.push(fp);
    } else {
      outOfScope.push(fp);
    }
  }

  return { inScope, outOfScope, noFlyHits };
}
