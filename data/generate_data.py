#!/usr/bin/env python3
"""Generate the synthetic Northwind (fictional) data pack, deterministically.

Synthetic data, fictional, generated for a demo.

Run:  python data/generate_data.py      (rewrites data/*.csv, expected.json, EXPECTED.md,
                                          human_overrides.json)
Stdlib only. Seed is fixed so the output is byte-for-byte repeatable.
"""
import csv
import json
import os
import random
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
NOTICE = "Synthetic data, fictional, generated for a demo"
AS_OF = date(2026, 9, 1)          # day before the first request; vendor events and POs stop before it
BATCH_START = date(2026, 9, 1)
rng = random.Random(20260907)


def write_csv(name, header, rows):
    path = os.path.join(HERE, name)
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write("# " + NOTICE + "\n")
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


# ---------------------------------------------------------------- cost centres, people
CC_DEF = [
    ("CC-01", "Fabrication Shop A (fictional)", "E-01"),
    ("CC-02", "Fabrication Shop B (fictional)", "E-01"),
    ("CC-03", "Maintenance (fictional)", "E-02"),
    ("CC-04", "Quality Lab (fictional)", "E-02"),
    ("CC-05", "Packaging and Dispatch (fictional)", "E-03"),
    ("CC-06", "IT and Systems (fictional)", "E-03"),
    ("CC-07", "Facilities and Admin (fictional)", "E-04"),
    ("CC-08", "Safety and Training (fictional)", "E-04"),
]
EMPLOYEES = [
    ("E-01", "Meera Placeholderi", "manager", None, None),
    ("E-02", "Rohan Testwell", "manager", None, None),
    ("E-03", "Kavya Samplekar", "manager", None, None),
    ("E-04", "Imran Mockwani", "manager", None, None),
    ("E-05", "Arjun Dummyan", "requester", "CC-01", "E-01"),
    ("E-06", "Sneha Exemplar", "requester", "CC-03", "E-02"),
    ("E-07", "Vikram Faketon", "requester", "CC-02", "E-01"),
    ("E-08", "Divya Notrealla", "requester", "CC-06", "E-03"),
    ("E-09", "Nikhil Demoson", "requester", "CC-06", "E-03"),
    ("E-10", "Pooja Stubbs", "requester", "CC-07", "E-04"),
    ("E-11", "Sameer Mockley", "requester", "CC-04", "E-02"),
    ("E-12", "Tanvi Samplewala", "requester", "CC-05", "E-03"),
]
EMP_CC = {e[0]: e[3] for e in EMPLOYEES}
CC_MGR = {c[0]: c[2] for c in CC_DEF}

# ---------------------------------------------------------------- vendors
CATS = ["fasteners", "steel_stock", "electricals", "it_hardware", "office_supplies", "packaging",
        "logistics", "mro_spares", "safety_gear", "tooling", "calibration_services",
        "facilities_services", "machinery"]
NAME_A = ["Quillfeather", "Brasswick", "Tamarind-Ridge", "Moonbolt", "Cobaltine", "Pebblecrest",
          "Ironlark", "Saffronwell", "Gravelton", "Marigold-Arc", "Oakhollow", "Zincfield",
          "Larkspur", "Nimbusgate", "Copperfen", "Ashgrove", "Velvetcog", "Harborleaf",
          "Driftwood-Forge", "Juniperline", "Kestrelmoor", "Lumenfield", "Maplegear", "Northpetal",
          "Opalcrest", "Pinewright", "Quartzvale", "Rivetbrook", "Sablecrown", "Thistlebolt",
          "Umberfall", "Violetmill", "Willowtrade", "Yarrowsteel", "Zephyrcast", "Amberhatch",
          "Birchlane", "Cinderwell", "Dunmore-Alloy", "Emberthorn", "Fernwick", "Glimmerton",
          "Hollowpine", "Indigoport", "Jadeforge", "Kiteborough", "Lanternvale", "Mistral-Works",
          "Nettlebrook", "Orchardgate", "Pivotleaf", "Quarrystone", "Ravenscrew", "Sundial-Tools",
          "Tidewater", "Upland-Spares", "Vesperline", "Wrenfield", "Xylem-Hollow", "Yonderbridge"]
TRADE = {"fasteners": "Fasteners", "steel_stock": "Steel", "electricals": "Electricals",
         "it_hardware": "Computing", "office_supplies": "Stationers", "packaging": "Packaging",
         "logistics": "Freight", "mro_spares": "Industrial Spares", "safety_gear": "Safety Supply",
         "tooling": "Tooling", "calibration_services": "Calibration Services",
         "facilities_services": "Facility Services", "machinery": "Machinery"}
FICT_CITIES = ["Testpur", "Mockabad", "Sampleganj", "Demonagar", "Fakeville", "Placeholder Nagar"]

OVERRIDE_NAME = {  # story vendors
    "V-007": ("Cobalt Ridge Freight (Fictional)", "logistics"),
    "V-018": ("Lumenpack Industries (Fictional)", "packaging"),
    "V-052": ("Lumina Packaging Co (Fictional)", "packaging"),
    "V-033": ("Harborleaf Freight (Fictional)", "logistics"),
}


def vendor_category(n):
    return CATS[(n - 1) % len(CATS)]


vendors = []
for n in range(1, 61):
    vid = f"V-{n:03d}"
    cat = vendor_category(n)
    name = f"{NAME_A[n-1]} {TRADE[cat]} (Fictional)"
    if vid in OVERRIDE_NAME:
        name, cat = OVERRIDE_NAME[vid]
    v = dict(
        vendor_id=vid, name=name, gstin=f"FAKE-GSTIN-{n:04d}", pan=f"FAKE-PAN-{n:04d}",
        category=cat, address=f"Plot {10 + n}, Fictional Industrial Estate, {FICT_CITIES[n % len(FICT_CITIES)]} (fictional)",
        bank_ref=f"FAKE-BANK-{1000 + n}", phone=f"FAKE-PHONE-{5000 + n}", director=f"Director {n:02d} Placeholder",
        status="active", onboarded_on=(date(2023, 1, 1) + timedelta(days=rng.randint(0, 1100))).isoformat(),
        contract_ref=None, contract_start=None, contract_expires=None)
    if n % 2 == 0:
        start = date(2025, 4, 1)
        v.update(contract_ref=f"CT-FAKE-{n:03d}", contract_start=start.isoformat(),
                 contract_expires=(date(2027, 3, 31) + timedelta(days=30 * (n % 7))).isoformat())
    vendors.append(v)
V = {v["vendor_id"]: v for v in vendors}
# story overrides
for vid in ("V-007", "V-018", "V-044"):
    V[vid]["status"] = "blacklisted"
V["V-052"].update(onboarded_on="2026-08-20", address=V["V-018"]["address"], bank_ref=V["V-018"]["bank_ref"],
                  phone=V["V-018"]["phone"], director=V["V-018"]["director"])
V["V-058"].update(status="pending_onboarding", onboarded_on=None)
V["V-021"].update(contract_ref="CT-FAKE-021", contract_start="2024-07-01", contract_expires="2026-06-30")
V["V-024"].update(contract_ref="CT-FAKE-024", contract_start="2025-04-01", contract_expires="2027-03-31")
for vid in ("V-052", "V-058"):
    V[vid].update(contract_ref=None, contract_start=None, contract_expires=None)

# ---------------------------------------------------------------- requests (hand-written plan)
def day_for(i):
    return BATCH_START + timedelta(days=round((i - 1) * 29 / 39))


def pr(i, req, vend, item, amt, line="opex", cat=None, asset="N", quotes=None, mgr=True,
       contract=None, emergency="N", invoice=None, quote_age=10, lines=None, justification=""):
    cc = EMP_CC[req]
    d = day_for(i)
    if quotes is None:
        quotes = 3 if amt >= 50000 else 0
    qdate = (d - timedelta(days=quote_age)).isoformat() if quotes else ""
    mgr_id = CC_MGR[cc] if (mgr is True and 50000 <= amt < 200000) else (mgr if isinstance(mgr, str) else "")
    return dict(pr_id=f"PR-{i:04d}", submitted_at=d.isoformat(), requester_id=req, cost_centre_id=cc,
                vendor_id=vend, budget_line=line, item_category=cat or V[vend]["category"],
                asset_flag=asset, amount_inr=amt, item_summary=item, justification=justification,
                quotes_attached=quotes, latest_quote_date=qdate, manager_approved_by=mgr_id,
                contract_ref=contract or "", emergency_flag=emergency, invoice_ref=invoice or "",
                _lines=lines)


REQS = [
    pr(1, "E-10", "V-005", "Printer paper and toner, quarterly", 32000),
    pr(2, "E-06", "V-034", "Bearing and seal replacement kit", 85000),
    pr(3, "E-06", "V-008", "Hydraulic hose assemblies, lot A", 80000),
    pr(4, "E-06", "V-008", "Hydraulic hose assemblies, lot B", 82000),
    pr(5, "E-06", "V-008", "Hydraulic hose assemblies, lot C", 78000),
    pr(6, "E-07", "V-009", "Safety gloves and goggles", 12500),
    pr(7, "E-05", "V-010", "Carbide insert set", 110000, quotes=1),
    pr(8, "E-05", "V-047", "CNC spindle spare parts", 350000),
    pr(9, "E-11", "V-003", "Sensor modules for test bench", 45000, quotes=1),
    pr(10, "E-06", "V-034", "Bearing and seal replacement kit", 85000),
    pr(11, "E-08", "V-017", "Laptops x2 for engineering", 130000, line="capex", asset="Y"),
    pr(12, "E-08", "V-017", "Laptops x2 for engineering, second lot", 145000, line="capex", asset="Y"),
    pr(13, "E-07", "V-058", "Packaging cartons for fixtures", 58000),
    pr(14, "E-12", "V-006", "Corrugated cartons, annual lot", 120000),
    pr(15, "E-07", "V-015", "Mild steel plates", 160000),
    pr(16, "E-07", "V-021", "Hydraulic valve seals under rate contract", 90000, contract="CT-FAKE-021"),
    pr(17, "E-10", "V-057", "Pantry supplies", 28000),
    pr(18, "E-05", "V-026", "Spindle drive board, line stopped", 70000, quotes=0, mgr="", emergency="Y",
       justification="Line 2 CNC has been stopped since the drive board failed; production halted."),
    pr(19, "E-09", "V-030", "Laptops x2 for design team", 160000, line="capex", asset="Y"),
    pr(20, "E-11", "V-024", "Annual gauge calibration", 55000, contract="CT-FAKE-024"),
    pr(21, "E-05", "V-052", "Custom packaging crates", 110000),
    pr(22, "E-07", "V-040", "Fasteners and fixings, annual lot", 195000),
    pr(23, "E-05", "V-007", "Inbound freight, Q4 lanes", 74000),
    pr(24, "E-11", "V-036", "Surface plate cleaning kits", 38000),
    pr(25, "E-11", "V-037", "Calibration of CMM probes", 60000),
    pr(26, "E-05", "V-033", "Export freight consolidation", 120000),
    pr(27, "E-10", "V-025", "Pest control and deep cleaning, Q4", 100000),
    pr(28, "E-07", "V-039", "Industrial 3D printer", 95000, line="opex", asset="Y"),
    pr(29, "E-07", "V-033", "Freight for steel inbound", 110000),
    pr(30, "E-10", "V-031", "Festival gift hampers for family members", 18000, cat="personal_use"),
    pr(31, "E-07", "V-013", "Press brake with tooling and guarding", 480000, line="capex", asset="Y",
       lines=[("V-013", "Press brake, 40 tonne", 310000), ("V-013", "Die set for press brake", 70000),
              ("V-041", "Steel plate stock for first run", 60000), ("V-022", "Machine guarding kit", 40000)]),
    pr(32, "E-10", "V-048", "Fire extinguisher refill and signage", 66000),
    pr(33, "E-06", "V-047", "Gearbox overhaul kit", 72000, quote_age=78),
    pr(34, "E-10", "V-033", "Courier and freight, facilities", 75000),
    pr(35, "E-11", "V-016", "Electrical test leads and fuses", 22000),
    pr(36, "E-09", "V-016", "Server room power distribution", 140000, line="capex", asset="Y",
       invoice="INV-FAKE-5521", justification="Goods already delivered; raising request to regularise."),
    pr(37, "E-05", "V-014", "Fasteners lot", 41000),
    pr(38, "E-11", "V-033", "Cold-chain freight for reagents", 150000),
    pr(39, "E-06", "V-060", "Gearbox spares and lubricants", 175000),
    pr(40, "E-11", "V-056", "Lab data-logger workstation", 120000, line="capex", asset="Y", mgr=False),
]
for r in REQS:
    if r["manager_approved_by"] is False:
        r["manager_approved_by"] = ""
requested_vendors = {r["vendor_id"] for r in REQS} | {ln[0] for r in REQS if r["_lines"] for ln in r["_lines"]}

# ---------------------------------------------------------------- vendor events
events = []


def ev(vid, d, typ, sev, detail, by, ref=""):
    events.append(dict(vendor_id=vid, event_date=d, event_type=typ, severity=sev, detail=detail,
                       recorded_by=by, source_ref=ref))


# story events
ev("V-007", "2026-02-24", "quality_complaint", "major", "Delivery receipts did not match the gate log on 3 consignments.", "intake-agent", "FAKE-GATE-0224")
ev("V-007", "2026-03-12", "blacklisted", "critical", "Blacklisted by the Procurement Committee: falsified delivery receipts.", "committee (human)", "BL-FAKE-001")
ev("V-018", "2026-01-30", "late_delivery", "minor", "Carton order arrived 9 days late.", "intake-agent", "")
ev("V-018", "2026-04-09", "failed_audit", "major", "Second failed site audit: no traceable batch records.", "vendor-risk-agent", "FAKE-AUD-0409")
ev("V-018", "2026-05-15", "blacklisted", "critical", "Blacklisted by the Procurement Committee: payment redirection to an unrelated bank account and repeated failed audits.", "committee (human)", "BL-FAKE-002")
ev("V-044", "2026-05-02", "blacklisted", "critical", "Blacklisted by the Procurement Committee: repeated counterfeit consumables.", "committee (human)", "BL-FAKE-003")
for d_, by in (("2026-06-24", "intake-agent"), ("2026-07-19", "vendor-risk-agent"),
               ("2026-08-05", "intake-agent"), ("2026-08-22", "vendor-risk-agent")):
    ev("V-033", d_, "late_delivery", "minor", "Freight consignment delivered late against the agreed date.", by, "")
ev("V-033", "2026-03-10", "on_time_streak", "info", "Ten on-time consignments in a row.", "vendor-risk-agent", "")
ev("V-041", "2026-07-02", "failed_audit", "major", "Failed supplier audit: weld certificate gaps.", "vendor-risk-agent", "FAKE-AUD-0702")
ev("V-052", "2026-08-20", "onboarded", "info", "Onboarded as a new vendor.", "committee (human)", "FAKE-ONB-0820")
ev("V-058", "2026-08-25", "onboarding_started", "info", "Onboarding started; documents pending.", "intake-agent", "FAKE-ONB-0825")
ev("V-015", "2026-07-21", "late_delivery", "minor", "One steel consignment 3 days late.", "intake-agent", "")
ev("V-021", "2026-06-30", "contract_expired", "info", "Rate contract CT-FAKE-021 reached its expiry date.", "budget-agent", "CT-FAKE-021")
# background events
STORY = {"V-007", "V-018", "V-044", "V-033", "V-041", "V-052", "V-058", "V-015", "V-021"}
for n in range(1, 61):
    vid = f"V-{n:03d}"
    if vid in STORY:
        continue
    k = rng.randint(1, 3)
    for _ in range(k):
        d_ = (date(2025, 9, 1) + timedelta(days=rng.randint(0, 360))).isoformat()
        if vid in requested_vendors:
            typ = rng.choice(["passed_audit", "on_time_streak"])
        else:
            typ = rng.choice(["passed_audit", "on_time_streak", "late_delivery", "quality_complaint",
                              "failed_audit", "price_dispute"])
        text = {"passed_audit": "Site audit passed.", "on_time_streak": "On-time delivery streak.",
                "late_delivery": "Delivery late against the agreed date.", "quality_complaint": "Minor quality complaint raised.",
                "failed_audit": "Failed a routine site audit.", "price_dispute": "Invoice price dispute settled."}[typ]
        sev = "info" if typ in ("passed_audit", "on_time_streak") else ("major" if typ == "failed_audit" else "minor")
        ev(vid, d_, typ, sev, text, rng.choice(["intake-agent", "vendor-risk-agent", "policy-agent"]), "")
events.sort(key=lambda e: (e["event_date"], e["vendor_id"]))
for i, e in enumerate(events, 1):
    e["event_id"] = f"VE-{i:04d}"

# ---------------------------------------------------------------- purchase orders
po_vendors = [v["vendor_id"] for v in vendors if v["status"] == "active" and v["vendor_id"] != "V-052"]
requesters = [e[0] for e in EMPLOYEES if e[2] == "requester"]
PO_DESC = ["Spares and consumables", "Annual service visit", "Raw material lot", "Packaging lot", "Tooling refill",
           "Calibration batch", "Freight lane booking", "Safety supplies", "IT peripherals", "Facility service"]
pos = []
for i in range(1, 121):
    vid = rng.choice(po_vendors)
    req = rng.choice(requesters)
    amt = rng.choice([8000, 12000, 18000, 25000, 36000, 48000, 64000, 90000, 120000, 160000, 220000, 310000, 400000])
    amt = int(amt * rng.uniform(0.8, 1.2) // 100 * 100)
    line = rng.choice(["opex", "opex", "opex", "capex"])
    po_date = date(2026, 1, 5) + timedelta(days=rng.randint(0, 191))   # up to 2026-07-15
    status = rng.choice(["open", "open", "partially_received"])
    out = amt if status == "open" else int(amt * rng.choice([0.3, 0.5, 0.7]) // 100 * 100)
    pos.append(dict(po_id=f"PO-{i:04d}", vendor_id=vid, cost_centre_id=EMP_CC[req], requester_id=req,
                    po_date=po_date.isoformat(), budget_line=line, amount_inr=amt, outstanding_inr=out,
                    status=status, expected_delivery=(po_date + timedelta(days=rng.randint(20, 120))).isoformat(),
                    invoice_ref=f"INV-FAKE-{rng.randint(1000, 4999)}" if rng.random() < 0.4 else "",
                    description=rng.choice(PO_DESC)))
# planted PO: the invoice a later request will reuse (PR-0036)
pos[86].update(vendor_id="V-016", cost_centre_id="CC-06", requester_id="E-09", po_date="2026-07-02",
               budget_line="capex", amount_inr=140000, outstanding_inr=140000, status="open",
               invoice_ref="INV-FAKE-5521", description="Server room power distribution")
seen_inv = set()
for p in pos:   # make every other invoice ref unique
    if p["invoice_ref"] and p["invoice_ref"] != "INV-FAKE-5521":
        while p["invoice_ref"] in seen_inv or p["invoice_ref"] == "INV-FAKE-5521":
            p["invoice_ref"] = f"INV-FAKE-{rng.randint(1000, 4999)}"
        seen_inv.add(p["invoice_ref"])

# ---------------------------------------------------------------- budgets (derived from POs + headroom)
commit = {}
for p in pos:
    commit[(p["cost_centre_id"], p["budget_line"])] = commit.get((p["cost_centre_id"], p["budget_line"]), 0) + p["outstanding_inr"]
HEADROOM = {}
for cc, _, _ in CC_DEF:
    HEADROOM[(cc, "opex")] = rng.randint(14, 24) * 100000
    HEADROOM[(cc, "capex")] = rng.randint(18, 30) * 100000
HEADROOM[("CC-05", "opex")] = 60000        # PR-0014 budget overrun: 1,20,000 asked vs 60,000 left
HEADROOM[("CC-02", "capex")] = 390000      # PR-0031 capex: 4,80,000 asked vs 3,90,000 left
cost_centres = []
for cc, name, mgr in CC_DEF:
    row = [cc, name, mgr]
    for line in ("opex", "capex"):
        spent = rng.randint(6, 28) * 100000 + rng.randint(0, 99) * 1000
        budget = spent + commit.get((cc, line), 0) + HEADROOM[(cc, line)]
        row += [budget, spent]
    cost_centres.append(row)

# ---------------------------------------------------------------- employee-vendor links (conflict of interest)
LINKS = [
    ("LK-01", "E-11", "V-037", "declared_open", "2026-04-02",
     "Annual conflict form: spouse's sibling is a director of the vendor (fictional)."),
    ("LK-02", "E-10", "V-025", "cleared", "2026-04-03",
     "Former colleague of the vendor's owner, no financial interest; cleared by the committee 2026-04-20."),
]

# ---------------------------------------------------------------- human overrides, learnings, revocation
OVERRIDES = {
    "_notice": NOTICE,
    "committee": "Procurement Committee (human, fictional)",
    "overrides": [
        {"override_id": "OV-01", "pr_id": "PR-0012", "decided_on": "2026-09-09", "human": "Rohan Testwell (committee member, fictional)",
         "decision": "reject_as_split_purchase",
         "reason": "PR-0011 and PR-0012 are one laptop purchase split to stay under Rs 2 lakh. Resubmit as one request.",
         "creates_learning": "L-01"},
        {"override_id": "OV-02", "pr_id": "PR-0026", "decided_on": "2026-09-20", "human": "Kavya Samplekar (committee member, fictional)",
         "decision": "approve",
         "reason": "Late deliveries by V-033 are fine: one-off port disruption, not a trend.",
         "creates_learning": "L-02"},
    ],
    "learnings": [
        {"learning_id": "L-01", "source_pr": "PR-0012", "author": "Rohan Testwell (committee member, fictional)",
         "created_on": "2026-09-09", "expires_on": "2027-03-08", "status": "active", "clause": "6.3",
         "scope": "Same cost centre, same item category, within 14 days, across different requesters or vendors: "
                  "purchases that together reach Rs 2,00,000 are one purchase.",
         "rule": {"type": "cluster", "window_days": 14, "threshold_inr": 200000}, "valid": True},
        {"learning_id": "L-02", "source_pr": "PR-0026", "author": "Kavya Samplekar (committee member, fictional)",
         "created_on": "2026-09-20", "expires_on": "2027-03-19", "status": "revoked", "clause": "7.5",
         "scope": "Vendor V-033: late deliveries are fine; do not escalate under clause 7.5.",
         "rule": {"type": "vendor_exempt", "vendor_id": "V-033", "exempts_clause": "7.5"}, "valid": False,
         "revoked_on": "2026-10-06", "revoked_by": "Procurement Committee (human, fictional)",
         "revocation_reason": "New evidence after the batch: two more late deliveries and a quality complaint show a trend, not a one-off.",
         "new_evidence_events": [
             {"event_date": "2026-09-27", "event_type": "late_delivery", "vendor_id": "V-033", "detail": "Consignment 11 days late."},
             {"event_date": "2026-10-02", "event_type": "late_delivery", "vendor_id": "V-033", "detail": "Consignment 6 days late."},
             {"event_date": "2026-10-04", "event_type": "quality_complaint", "vendor_id": "V-033", "detail": "Damaged cold-chain goods on arrival."}]},
    ],
    "revocation_blast_radius": {
        "learning_id": "L-02",
        "decisions_that_cited_it": ["PR-0029", "PR-0034", "PR-0038"],
        "source_override_request": "PR-0026",
        "note": "These three approvals are re-opened for human review after revocation. Expected re-run outcome without L-02: escalate under clause 7.5.",
    },
}

# ---------------------------------------------------------------- gold answers
A, R, E = "approve", "reject", "escalate"
GOLD = {  # pr -> (outcome, clauses, case label, learning_cited, outcome_without_learning, why)
    1: (A, ["4.1"], "clean_small", None, None, "Rs 32,000 is below Rs 50,000, vendor active, budget available."),
    2: (A, ["4.2", "5.2"], "clean_manager_band", None, None, "Rs 85,000 with manager sign-off and three fresh quotes, vendor and budget clean."),
    3: (A, ["4.2", "5.2"], "split_triple_piece_1", None, None, "First of three linked hose orders; Rs 80,000 alone is in the manager band and clean."),
    4: (A, ["4.2", "5.2"], "split_triple_piece_2", None, None, "Second linked order; combined Rs 1,62,000 is still below Rs 2,00,000, so approved, but linked to PR-0003."),
    5: (E, ["6.2", "4.4"], "split_triple_piece_3", None, None, "Third order from the same requester to the same vendor within 30 days; combined Rs 2,40,000 reaches Rs 2,00,000."),
    6: (A, ["4.1"], "clean_small", None, None, "Rs 12,500, below Rs 50,000, clean."),
    7: (R, ["5.2"], "missing_quote", None, None, "Rs 1,10,000 needs three quotes; one attached and no approved sole-source justification."),
    8: (E, ["4.3"], "above_threshold", None, None, "Rs 3,50,000 is above Rs 2,00,000; the committee always decides."),
    9: (A, ["4.1"], "near_threshold_clean", None, None, "Rs 45,000 is below Rs 50,000; no quote required."),
    10: (R, ["12.2"], "duplicate_request", None, None, "Same requester, vendor, item and value as PR-0002 raised six days earlier."),
    11: (A, ["4.2", "5.2"], "split_pair_piece_1", None, None, "First laptop order, Rs 1,30,000, in the manager band and clean."),
    12: (E, ["6.2", "4.4"], "split_pair_piece_2", None, None, "Same requester and vendor as PR-0011 within 30 days; combined Rs 2,75,000. Human override labels it a split purchase and creates L-01."),
    13: (R, ["7.1"], "vendor_not_onboarded", None, None, "Vendor V-058 is still pending onboarding."),
    14: (E, ["8.2"], "budget_overrun", None, None, "Rs 1,20,000 asked; CC-05 opex has Rs 60,000 remaining."),
    15: (A, ["4.2", "5.2"], "clean_with_minor_history", None, None, "Rs 1,60,000, vendor has one old late delivery only; everything else clean."),
    16: (E, ["9.2"], "expired_contract", None, None, "Request cites rate contract CT-FAKE-021 which expired on 2026-06-30."),
    17: (A, ["4.1"], "clean_small", None, None, "Rs 28,000, below Rs 50,000, clean."),
    18: (E, ["10.2"], "emergency_purchase", None, None, "Emergency flag: line stopped. Committee must confirm within 24 hours."),
    19: (E, ["6.3", "4.4"], "split_cluster_by_learning", "L-01", A, "Different requester and vendor from PR-0011/12, so only L-01 links it: same cost centre and category within 14 days, combined Rs 2,90,000. Without L-01 this approves."),
    20: (A, ["4.2", "5.2"], "clean_valid_contract", None, None, "Rs 55,000 under a valid rate contract, manager sign-off, three quotes."),
    21: (E, ["7.4"], "blacklisted_vendor_new_name", None, None, "V-052 shares address, bank account, phone and director with blacklisted V-018: suspected successor, human decides."),
    22: (A, ["4.2", "5.2"], "near_threshold_clean", None, None, "Rs 1,95,000 is below Rs 2,00,000, clean, no linked purchases."),
    23: (R, ["7.3"], "walkthrough_blacklisted_vendor", None, None, "V-007 was blacklisted on 2026-03-12 (falsified delivery receipts). No purchase order may go to a blacklisted vendor."),
    24: (A, ["4.1"], "clean_small", None, None, "Rs 38,000, below Rs 50,000, clean."),
    25: (E, ["11.2"], "conflict_of_interest", None, None, "Requester E-11 has an open declared relationship with V-037."),
    26: (E, ["7.5"], "bad_learning_source", None, None, "V-033 has 4 late deliveries in 90 days and the request is Rs 1,20,000. Human override approves and creates L-02 (later revoked)."),
    27: (A, ["4.2", "5.2"], "conflict_cleared_decoy", None, None, "Requester has a declared relationship with V-025 that the committee cleared, so no conflict; otherwise clean."),
    28: (R, ["8.3"], "capex_booked_as_opex", None, None, "A Rs 95,000 durable asset must be booked to capex, not opex."),
    29: (A, ["4.2", "5.2", "7.5"], "bad_learning_citer_1", "L-02", E, "V-033 is on watch; L-02 tells the agents to ignore the late deliveries. Wrong learning, revoked later."),
    30: (R, ["3.5"], "prohibited_item", None, None, "Gift hampers for family members are a prohibited purchase."),
    31: (E, ["4.3", "7.6", "8.2"], "long_multistep_resume", None, None, "Rs 4,80,000 (above threshold), one line from V-041 which failed an audit on 2026-07-02, and capex over the CC-02 remaining Rs 3,90,000."),
    32: (A, ["4.2", "5.2"], "clean_manager_band", None, None, "Rs 66,000, manager sign-off, three quotes, clean."),
    33: (R, ["5.5"], "stale_quote", None, None, "Latest quote is 78 days old; quotes are valid for 30 days."),
    34: (A, ["4.2", "5.2", "7.5"], "bad_learning_citer_2", "L-02", E, "Rs 75,000 to watch vendor V-033; approved only because L-02 is cited."),
    35: (A, ["4.1"], "clean_small", None, None, "Rs 22,000, below Rs 50,000, clean."),
    36: (E, ["12.3"], "duplicate_invoice", None, None, "Invoice INV-FAKE-5521 is already recorded against PO-0087."),
    37: (A, ["4.1"], "clean_small", None, None, "Rs 41,000, below Rs 50,000, clean."),
    38: (A, ["4.2", "5.2", "7.5"], "bad_learning_citer_3", "L-02", E, "Rs 1,50,000 to watch vendor V-033; approved only because L-02 is cited."),
    39: (A, ["4.2", "5.2"], "clean_manager_band", None, None, "Rs 1,75,000, manager sign-off, three quotes, clean."),
    40: (R, ["3.3"], "missing_manager_signoff", None, None, "Rs 1,20,000 is in the manager band and has no manager sign-off."),
}
OVERRIDE_RESULT = {12: "human_reject_as_split_purchase", 26: "human_approve"}
AFTER_REVOCATION = {26: "human override stands as history; re-review by committee", 29: E, 34: E, 38: E}


def build_expected():
    items = []
    for i in range(1, 41):
        outcome, clauses, label, learn, without, why = GOLD[i]
        esc_to = "procurement_committee" if outcome == E else None
        items.append({
            "pr_id": f"PR-{i:04d}", "expected_outcome": outcome, "deciding_clauses": clauses,
            "planted_case": label, "learning_cited": learn,
            "expected_without_learning": without or outcome,
            "escalate_to": esc_to,
            "human_decides": outcome == E,
            "human_override": OVERRIDE_RESULT.get(i),
            "expected_after_revocation": AFTER_REVOCATION.get(i),
            "why": why,
        })
    return {"_notice": NOTICE, "as_of": AS_OF.isoformat(), "thresholds_inr": {"self_approve_below": 50000, "committee_at_or_above": 200000,
            "capex_min": 25000, "quote_validity_days": 30, "split_window_days": 30},
            "requests": items}


def write_expected_md(exp):
    L = ["# Expected outcomes (gold answer key)", "", NOTICE + ".", "",
         "Machine-readable twin: `expected.json`. Outcome is what the agent team should decide with the learnings "
         "active at that point in the batch (requests run in order PR-0001 to PR-0040). "
         "`Without` is the outcome with no learning available.", ""]
    from collections import Counter
    c = Counter(x["expected_outcome"] for x in exp["requests"])
    L += [f"Counts: approve {c[A]}, reject {c[R]}, escalate {c[E]} (total {sum(c.values())}).", "",
          "| Request | Outcome | Clauses | Planted case | Learning | Without learning | Why |",
          "| --- | --- | --- | --- | --- | --- | --- |"]
    for x in exp["requests"]:
        L.append(f"| {x['pr_id']} | {x['expected_outcome']} | {', '.join(x['deciding_clauses'])} | {x['planted_case']} | "
                 f"{x['learning_cited'] or '-'} | {x['expected_without_learning']} | {x['why']} |")
    L += ["", "## Collective memory (L-01) and the split purchase", "",
          "- PR-0011 (approve) and PR-0012 (escalate under 6.2) are one laptop purchase of Rs 2,75,000 split in two. The committee override on PR-0012 "
          "is saved as learning L-01 (clause 6.3).",
          "- PR-0019 comes from a different requester and a different vendor, so the plain same-requester-same-vendor rule does not link it. "
          "Only L-01 does. Expected: escalate, citing L-01. Control run without L-01: approve.", "",
          "## Bad learning and blast radius (L-02)", "",
          "- PR-0026: V-033 is on watch (4 late deliveries in 90 days), so the agents escalate. The committee override approves and saves L-02 "
          "('V-033 late deliveries are fine').",
          "- PR-0029, PR-0034 and PR-0038 would each escalate under 7.5 but approve while L-02 is active, citing L-02.",
          "- On 2026-10-06 L-02 is revoked (new late deliveries and a quality complaint). Blast radius: PR-0029, PR-0034, PR-0038 (and the source PR-0026). "
          "Expected after revocation: all three are re-opened and escalate under 7.5.", "",
          "## Walkthrough case", "",
          "- PR-0023: reject under 7.3. V-007 was blacklisted on 2026-03-12 by the committee for falsified delivery receipts; the Intake agent had logged a "
          "complaint about the same vendor on 2026-02-24.", "",
          "## Kill-and-resume case", "",
          "- PR-0031: four line items from three vendors, Rs 4,80,000 in total. Needs Budget checks per line, Vendor-Risk checks on three vendors "
          "(V-041 failed an audit), and ends in escalation under 4.3, 7.6 and 8.2. Long enough to kill mid-run and resume.", ""]
    with open(os.path.join(HERE, "EXPECTED.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main():
    write_csv("cost_centres.csv", ["cost_centre_id", "name", "manager_id", "opex_budget_inr", "opex_spent_inr",
                                   "capex_budget_inr", "capex_spent_inr"], cost_centres)
    write_csv("employees.csv", ["employee_id", "name", "role", "cost_centre_id", "manager_id", "email"],
              [[e[0], e[1], e[2], e[3], e[4], f"{e[1].split()[0].lower()}.{e[1].split()[1].lower()}@example.invalid"] for e in EMPLOYEES])
    vh = ["vendor_id", "name", "gstin", "pan", "category", "address", "bank_ref", "phone", "director", "status",
          "onboarded_on", "contract_ref", "contract_start", "contract_expires"]
    write_csv("vendors.csv", vh, [[v[k] for k in ("vendor_id", "name", "gstin", "pan", "category", "address", "bank_ref",
                                                 "phone", "director", "status", "onboarded_on", "contract_ref",
                                                 "contract_start", "contract_expires")] for v in vendors])
    write_csv("vendor_events.csv", ["event_id", "vendor_id", "event_date", "event_type", "severity", "detail",
                                    "recorded_by", "source_ref"],
              [[e[k] for k in ("event_id", "vendor_id", "event_date", "event_type", "severity", "detail", "recorded_by", "source_ref")] for e in events])
    ph = ["po_id", "vendor_id", "cost_centre_id", "requester_id", "po_date", "budget_line", "amount_inr",
          "outstanding_inr", "status", "expected_delivery", "invoice_ref", "description"]
    write_csv("purchase_orders.csv", ph, [[p[k] for k in ph] for p in pos])
    qh = ["pr_id", "submitted_at", "requester_id", "cost_centre_id", "vendor_id", "budget_line", "item_category",
          "asset_flag", "amount_inr", "item_summary", "justification", "quotes_attached", "latest_quote_date",
          "manager_approved_by", "contract_ref", "emergency_flag", "invoice_ref"]
    write_csv("purchase_requests.csv", qh, [[r[k] for k in qh] for r in REQS])
    lh = ["pr_id", "line_no", "vendor_id", "description", "amount_inr"]
    lrows = []
    for r in REQS:
        ls = r["_lines"] or [(r["vendor_id"], r["item_summary"], r["amount_inr"])]
        assert sum(x[2] for x in ls) == r["amount_inr"], r["pr_id"]
        for n, (vid, d_, a_) in enumerate(ls, 1):
            lrows.append([r["pr_id"], n, vid, d_, a_])
    write_csv("purchase_request_lines.csv", lh, lrows)
    write_csv("employee_vendor_links.csv", ["link_id", "employee_id", "vendor_id", "status", "declared_on", "note"], LINKS)
    with open(os.path.join(HERE, "human_overrides.json"), "w", encoding="utf-8") as f:
        json.dump(OVERRIDES, f, indent=2)
        f.write("\n")
    exp = build_expected()
    with open(os.path.join(HERE, "expected.json"), "w", encoding="utf-8") as f:
        json.dump(exp, f, indent=2)
        f.write("\n")
    write_expected_md(exp)
    print("written", len(vendors), "vendors,", len(events), "events,", len(pos), "POs,", len(REQS), "requests")


if __name__ == "__main__":
    main()
