from countersign.agents.base import Agent


class VendorRisk(Agent):
    name = "vendor_risk"
    clauses = ("7.1", "7.3", "7.4", "7.5", "7.6", "12.2", "12.3")
    tier = "fast"
    reads = ("sql:vendor_status_and_contract", "sql:vendor_recent_events", "sql:vendor_successor_check",
             "sql:conflict_links", "sql:open_pos_per_vendor")
