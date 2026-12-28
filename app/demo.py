"""Judge-demo surface: the scripted incident rendered as a web page, plus
an optional false-claim injection run.

The demo always runs the deterministic stub pipeline over synthetic
telemetry, so it is freely runnable with no provider key and no run token
(unless an operator configures one). The injected claims below are the
demo's centrepiece: they are plausible, confidently worded, and false —
each in a different way — and the verifier is expected to reject every one
of them, on the record, with its reason.
"""
from __future__ import annotations

import html
import json

from .agents import Claim

# Three false claims, one per failure mode the verifier exists to catch:
# a wrong root cause the telemetry contradicts, a citation to a tool
# output that does not exist, and a real metric with a wrong number.
FALSE_CLAIMS = [
    Claim("demo-tls",
          "The outage was caused by the payments-db TLS certificate expiring.",
          "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    Claim("demo-fabcite",
          "The pool wait queue reached 137.",
          "metric_change", ["metrics:pool-backup"],
          {"metric": "pool_wait", "from": 0, "to": 137}),
    Claim("demo-wrongnum",
          "Retry attempts rose from 40/min to 500/min.",
          "metric_change", ["metrics:clients"],
          {"metric": "retry_attempts_per_min", "from": 40, "to": 500}),
]


def _excerpt(outputs: dict, cid: str) -> str:
    if cid not in outputs:
        return "no such tool output exists in this run — nothing backs this citation"
    text = json.dumps(outputs[cid])
    return text if len(text) <= 240 else text[:237] + "..."


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def _evidence_id(cid: str) -> str:
    return _esc(f"evidence-{cid}")


def _citation_row(outputs: dict, cid: str) -> str:
    label = f"<code>{_esc(cid)}</code>"
    if cid in outputs:
        label = f'<a href="#{_evidence_id(cid)}">{label}</a>'
    return f"<li>{label}: {_esc(_excerpt(outputs, cid))}</li>"


def _evidence_section(outputs: dict) -> str:
    # The id sits on the <pre> inside <details>, so following a citation link
    # opens the collapsed block without any script.
    return "".join(
        f"<details><summary><code>{_esc(cid)}</code></summary>"
        f'<pre class="evidence" id="{_evidence_id(cid)}">'
        f"{_esc(json.dumps(payload, indent=2))}</pre></details>"
        for cid, payload in outputs.items()) or "<p>none — no tool output was captured</p>"


def _claim_row(claim: dict, outputs: dict, *, rejected: bool) -> str:
    evidence = "".join(_citation_row(outputs, cid) for cid in claim["citations"])
    if rejected:
        evidence = evidence or "<li>no usable citation</li>"
        return (
            '<article class="claim rejected">'
            f"<p class=\"claim-text\">{_esc(claim['text'] or '(no readable claim text)')}</p>"
            f"<p><b>Verifier reason:</b> {_esc(claim['reason'])} "
            f"<code>{_esc(claim['reason_code'])}</code></p>"
            f"<p><b>Evidence checked:</b></p><ul>{evidence}</ul>"
            "</article>")
    return (
        '<article class="claim shipped">'
        f"<p class=\"claim-text\">{_esc(claim['text'])}</p>"
        f"<p><b>Evidence checked:</b></p><ul>{evidence}</ul>"
        "</article>")


_PAGE = """<!doctype html>
<html><head><title>Verified Incident Response — demo run</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 1100px; padding: 0 1rem; }}
.banner {{ background: #fff3cd; border: 1px solid #d6a419; padding: .6rem 1rem; border-radius: 6px; }}
.columns {{ display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; align-items: start; }}
@media (max-width: 800px) {{ .columns {{ grid-template-columns: 1fr; }} }}
.claim {{ border: 1px solid #ccc; border-radius: 6px; padding: .6rem 1rem; margin: .6rem 0; }}
.shipped {{ border-left: 6px solid #1a7f37; }}
.rejected {{ border-left: 6px solid #b42318; background: #fdf3f2; }}
.claim-text {{ font-weight: 600; }}
pre {{ white-space: pre-wrap; background: #f6f8fa; padding: 1rem; border-radius: 6px; }}
pre.evidence {{ max-height: 24rem; overflow: auto; }}
pre.evidence:target {{ outline: 3px solid #d6a419; }}
li {{ overflow-wrap: anywhere; }}
code {{ background: #f0f0f0; padding: 0 .25rem; }}
</style></head>
<body>
<p><a href="/">← back to start</a> · <a href="/traces">traces</a></p>
<h1>Verified Incident Response — demo run</h1>
<p class="banner"><b>Synthetic telemetry.</b> This run uses the deterministic
stub pipeline over synthetic data for the scripted incident
<b>INC-001-payments-pool</b> — "Retry storm drowns the payments DB pool".
No live LLM inference is involved in this demo run.</p>
{injected_banner}
<p><b>Triage:</b> {triage}</p>
<p><b>Outcome:</b> {shipped_count} claims shipped, {rejected_count} rejected
in {wall}s (provider: {provider}, model: {model}).</p>
{degraded}
<div class="columns">
<section>
<h2>✅ Shipped — every claim verified against its evidence</h2>
{shipped}
</section>
<section>
<h2>⛔ Rejected — the verifier said no</h2>
{rejected}
</section>
</div>
<h2>Verified timeline</h2>
<ul>{timeline}</ul>
<h2>Postmortem draft</h2>
<pre>{postmortem}</pre>
<h2>Evidence captured in this run</h2>
<p>The exact tool outputs the verifier checked, unedited. Citations above link here.</p>
{evidence}
</body></html>"""


def render_demo_page(report: dict, *, injected: bool) -> str:
    """Render a pipeline report as the judge-facing demo page: shipped
    claims beside rejected claims, each rejection with the verifier's
    reason and the evidence it checked. All evidence shown comes from the
    report itself; nothing is collected again here."""
    outputs = report["tool_outputs"]
    shipped = report.get("claims_shipped", [])
    rejected = report.get("claims_rejected", [])
    injected_banner = ""
    if injected:
        caught = sum(1 for r in rejected
                     if str(r.get("claim_id", "")).startswith("demo-"))
        injected_banner = (
            '<p class="banner"><b>False-claim injection: ON.</b> '
            f"{report.get('claims_injected', 0)} plausible but unsupported "
            "claims were added to the draft before verification. "
            f"The verifier rejected {caught} of them; they are in the "
            "rejected column with its reasons.</p>")
    triage = report.get("triage", {})
    triage_text = (f"{triage.get('severity', '')} — {triage.get('summary', '')}"
                   if triage else "")
    degraded = ""
    if report.get("degraded_mode"):
        degraded = (f"<p><b>Degraded mode:</b> "
                    f"{_esc(report['degraded_mode'])}</p>")
    timeline = "".join(
        f"<li><b>{_esc(item.get('time'))}</b> — {_esc(item.get('event'))}</li>"
        for item in report.get("timeline", [])) or "<li>none</li>"
    return _PAGE.format(
        injected_banner=injected_banner,
        triage=_esc(triage_text),
        shipped_count=len(shipped),
        rejected_count=len(rejected),
        wall=_esc(report.get("wall_seconds", "")),
        provider=_esc(report.get("provider", "")),
        model=_esc(report.get("model", "")),
        degraded=degraded,
        shipped="".join(_claim_row(c, outputs, rejected=False) for c in shipped)
                or "<p>none</p>",
        rejected="".join(_claim_row(r, outputs, rejected=True) for r in rejected)
                 or "<p>none — every drafted claim was supported</p>",
        timeline=timeline,
        postmortem=_esc(report.get("postmortem", "")),
        evidence=_evidence_section(outputs),
    )
