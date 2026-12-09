from countersign.agents.base import Agent


class Intake(Agent):
    name = "intake"
    clauses = ("3.3", "3.5", "5.2", "5.5")
    tier = "fast"
    reads = ("sql:purchase_request", "sql:pr_lines", "sql:employee", "sql:cost_centre")
