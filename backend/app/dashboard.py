"""Self-contained HTML Guardrail Dashboard renderer (zero external CDN deps)."""

from __future__ import annotations

import html

from .config import AgentPolicy


def render_dashboard_html(policy: AgentPolicy) -> str:
    """Render an interactive dark/light Guardrail Dashboard HTML page."""
    no_fly_items = "".join(
        f'<span class="pill danger">{html.escape(pat)}</span>'
        for pat in policy.no_fly_zones
    ) or '<span class="muted">None configured</span>'

    scope_rows = "".join(
        (
            "<tr>"
            f"<td><code>{html.escape(s.name)}</code></td>"
            f"<td>{html.escape(', '.join(s.allowed_paths) or '(any)')}</td>"
            f"<td>{html.escape(', '.join(s.allowed_symbols) or '(all)')}</td>"
            f"<td>{html.escape(s.intent or '—')}</td>"
            "</tr>"
        )
        for s in policy.allowed_scopes
    ) or '<tr><td colspan="4" class="muted">No scopes defined</td></tr>'

    scope_options = "".join(
        f'<option value="{html.escape(s.name)}">{html.escape(s.name)}</option>'
        for s in policy.allowed_scopes
    )

    rule_rows = "".join(
        (
            "<tr>"
            f"<td><code>{html.escape(r.name)}</code></td>"
            f"<td><code>{html.escape(r.source_pattern)}</code></td>"
            f"<td><code>{html.escape(r.target_pattern)}</code></td>"
            f"<td>{html.escape(r.description or '—')}</td>"
            "</tr>"
        )
        for r in policy.migration_rules
    ) or '<tr><td colspan="4" class="muted">No migration rules defined</td></tr>'

    g = policy.guardrails
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>GitHub Agent — Guardrail Dashboard</title>
  <style>
    :root {{
      --bg: #0f172a; --card: #1e293b; --text: #f1f5f9; --muted: #94a3b8;
      --border: #334155; --accent: #38bdf8; --ok: #22c55e; --bad: #ef4444;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --muted: #64748b;
        --border: #e2e8f0; --accent: #0284c7; --ok: #16a34a; --bad: #dc2626;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg); color: var(--text); margin: 0; padding: 24px; line-height: 1.5;
    }}
    .container {{ max-width: 980px; margin: 0 auto; }}
    h1 {{ margin: 0 0 4px; font-size: 1.6rem; }}
    h2 {{ margin: 0 0 12px; font-size: 1.1rem; color: var(--accent); }}
    .subtitle {{ color: var(--muted); margin: 0 0 24px; }}
    .card {{
      background: var(--card); border: 1px solid var(--border);
      border-radius: 10px; padding: 18px 20px; margin-bottom: 18px;
    }}
    .pill {{
      display: inline-block; padding: 3px 10px; border-radius: 999px;
      font-size: 0.85rem; margin: 2px 6px 2px 0; font-family: ui-monospace, monospace;
    }}
    .pill.danger {{ background: rgba(239, 68, 68, 0.16); color: var(--bad); border: 1px solid var(--bad); }}
    .pill.ok {{ background: rgba(34, 197, 94, 0.16); color: var(--ok); border: 1px solid var(--ok); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
    th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-weight: 600; }}
    .muted {{ color: var(--muted); }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }}
    .stat {{ padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; }}
    .stat-label {{ font-size: 0.78rem; color: var(--muted); text-transform: uppercase; }}
    .stat-value {{ font-size: 1.15rem; font-weight: 700; }}
    label {{ display: block; font-size: 0.85rem; color: var(--muted); margin: 10px 0 4px; }}
    input[type="text"], select, textarea {{
      width: 100%; padding: 8px 10px; border-radius: 6px; border: 1px solid var(--border);
      background: var(--bg); color: var(--text); font-family: ui-monospace, monospace;
    }}
    button {{
      margin-top: 14px; padding: 9px 16px; border-radius: 6px; border: none;
      background: var(--accent); color: #fff; font-weight: 600; cursor: pointer;
    }}
    pre {{
      background: var(--bg); border: 1px solid var(--border); border-radius: 8px;
      padding: 12px; overflow-x: auto; white-space: pre-wrap; font-size: 0.85rem;
    }}
  </style>
</head>
<body>
  <div class="container">
    <h1>GitHub Agent — Guardrail Dashboard</h1>
    <p class="subtitle">Deterministic scope locking, No-Fly Zones, and live PR Verification Receipt tester (Policy v{html.escape(policy.version)}).</p>

    <section class="card">
      <h2>No-Fly Zones</h2>
      <div>{no_fly_items}</div>
    </section>

    <section class="card">
      <h2>Allowed Scopes</h2>
      <table>
        <thead><tr><th>Name</th><th>Allowed Paths</th><th>Allowed Symbols</th><th>Intent</th></tr></thead>
        <tbody>{scope_rows}</tbody>
      </table>
    </section>

    <section class="card">
      <h2>Migration Rules</h2>
      <table>
        <thead><tr><th>Rule</th><th>Source</th><th>Target</th><th>Description</th></tr></thead>
        <tbody>{rule_rows}</tbody>
      </table>
    </section>

    <section class="card">
      <h2>Guardrails Config</h2>
      <div class="grid">
        <div class="stat"><div class="stat-label">Max Retries</div><div class="stat-value">{g.max_retries}</div></div>
        <div class="stat"><div class="stat-label">Approval Receipt</div><div class="stat-value">{'Required' if g.require_approval_receipt else 'Optional'}</div></div>
        <div class="stat"><div class="stat-label">Draft PR</div><div class="stat-value">{'Required' if g.require_draft_pr else 'Optional'}</div></div>
        <div class="stat"><div class="stat-label">Override Label</div><div class="stat-value" style="font-size:0.9rem">{html.escape(g.allow_no_fly_override_label)}</div></div>
      </div>
    </section>

    <section class="card">
      <h2>Live Guardrail Tester</h2>
      <form id="tester-form">
        <label for="changed_files">Changed Files (comma-separated)</label>
        <input id="changed_files" name="changed_files" type="text" placeholder="examples/footer.tsx, auth/login.py" required />
        <label for="active_scope_name">Active Scope</label>
        <select id="active_scope_name" name="active_scope_name">
          <option value="">(none)</option>
          {scope_options}
        </select>
        <label for="intent">Declared Intent (optional)</label>
        <input id="intent" name="intent" type="text" placeholder="Modify footer component only" />
        <label><input id="has_no_fly_override" name="has_no_fly_override" type="checkbox" /> Apply No-Fly Zone Override</label>
        <button type="submit">Evaluate Guardrails</button>
      </form>
      <div id="result" style="margin-top:16px; display:none;">
        <div id="status-badge"></div>
        <pre id="receipt-md"></pre>
      </div>
    </section>
  </div>

  <script>
    document.getElementById("tester-form").addEventListener("submit", async (e) => {{
      e.preventDefault();
      const filesRaw = document.getElementById("changed_files").value;
      const changed_files = filesRaw.split(",").map(s => s.trim()).filter(Boolean);
      const scopeVal = document.getElementById("active_scope_name").value;
      const intentVal = document.getElementById("intent").value.trim();
      const has_no_fly_override = document.getElementById("has_no_fly_override").checked;

      const payload = {{
        changed_files,
        active_scope_name: scopeVal || null,
        intent: intentVal || null,
        has_no_fly_override
      }};
      const resp = await fetch("/guardrails/evaluate", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify(payload)
      }});
      const data = await resp.json();
      const resultEl = document.getElementById("result");
      const badgeEl = document.getElementById("status-badge");
      const mdEl = document.getElementById("receipt-md");
      resultEl.style.display = "block";
      if (!resp.ok) {{
        badgeEl.innerHTML = '<span class="pill danger">ERROR</span> ' + (data.detail || "Evaluation failed");
        mdEl.textContent = JSON.stringify(data, null, 2);
        return;
      }}
      const ok = data.conclusion === "success";
      badgeEl.innerHTML = ok
        ? '<span class="pill ok">PASS</span> Scope Match: ' + data.receipt.scope_match_pct + '%'
        : '<span class="pill danger">BLOCKED</span> Violations: ' + data.receipt.violations.length;
      mdEl.textContent = data.markdown_summary;
    }});
  </script>
</body>
</html>
"""
