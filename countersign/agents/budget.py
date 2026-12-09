from countersign.agents.base import Agent


class Budget(Agent):
    name = "budget"
    clauses = ("8.2", "8.3", "11.2")
    tier = "fast"
    reads = ("sql:budget_remaining",)
