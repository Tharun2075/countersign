from types import SimpleNamespace

from countersign.agents.base import Agent
from countersign.rules import precedence


class Approver(Agent):
    """Reads only the other agents' findings (clause 3.7) and proposes the outcome under the
    precedence rules (3.6, 3.8, 3.9). Off mode: precedence over the other agents' own checks
    (ctx.agent_findings), with and without learnings; never the verifier's findings. The verifier
    decides; a disagreement is shown on the card."""
    name = "approver"
    clauses = ("3.6", "3.8", "3.9")
    tier = "strong"
    reads = ("findings:*",)

    def tools(self, ctx):
        return [{"name": f"findings:{a}"} for a in ("intake", "policy", "budget", "vendor_risk")]

    def own_findings(self, ctx, *, memory: bool) -> list:
        key = "after" if memory else "before"
        return [f for a, d in (getattr(ctx, "agent_findings", None) or {}).items() if a != self.name
                for f in d.get(key, [])]

    def template_proposal(self, ctx, findings):
        fs = [SimpleNamespace(clause=f.get("clause"), result=f.get("result"), learning=f.get("learning"))
              for f in findings]
        outcome, _esc, clauses = precedence.decide(fs)
        why = (f"Agent findings match clauses {', '.join(clauses)}; precedence gives {outcome}." if clauses
               else f"No agent finding matched a blocking pattern; precedence gives {outcome}.")
        return {"agent": self.name, "proposal": outcome, "rationale": why, "model": None,
                "input_tokens": 0, "output_tokens": 0}
