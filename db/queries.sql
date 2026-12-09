-- Synthetic data, fictional, generated for a demo
-- Queries the Budget, Vendor-Risk and Policy agents run. Named parameters use :name.
-- db/seed.py run_query() turns :name into the driver's style (SQLite: :name, pg8000: %(name)s).
-- Dates are passed in by the caller as ISO strings (window_start, as_of) so the SQL stays portable.
-- Each block starts with "-- name: <query_name>" followed by "-- agent: <who runs it>".

-- name: budget_remaining
-- agent: budget
-- params: cost_centre_id, budget_line ('opex' or 'capex')
-- Remaining = annual budget - spent - outstanding value of open POs (policy clause 8.1).
SELECT c.cost_centre_id,
       CAST(:budget_line AS TEXT) AS budget_line,
       CASE WHEN :budget_line = 'capex' THEN c.capex_budget_inr ELSE c.opex_budget_inr END AS budget_inr,
       CASE WHEN :budget_line = 'capex' THEN c.capex_spent_inr  ELSE c.opex_spent_inr  END AS spent_inr,
       COALESCE((SELECT SUM(p.outstanding_inr) FROM purchase_orders p
                 WHERE p.cost_centre_id = c.cost_centre_id AND p.budget_line = :budget_line), 0) AS open_po_inr,
       (CASE WHEN :budget_line = 'capex' THEN c.capex_budget_inr ELSE c.opex_budget_inr END)
       - (CASE WHEN :budget_line = 'capex' THEN c.capex_spent_inr ELSE c.opex_spent_inr END)
       - COALESCE((SELECT SUM(p.outstanding_inr) FROM purchase_orders p
                   WHERE p.cost_centre_id = c.cost_centre_id AND p.budget_line = :budget_line), 0) AS remaining_inr
FROM cost_centres c
WHERE c.cost_centre_id = :cost_centre_id;

-- name: open_pos_per_vendor
-- agent: budget
-- params: vendor_id
SELECT p.po_id, p.cost_centre_id, p.requester_id, p.po_date, p.budget_line, p.amount_inr,
       p.outstanding_inr, p.status, p.invoice_ref
FROM purchase_orders p
WHERE p.vendor_id = :vendor_id
ORDER BY p.po_date;

-- name: split_same_requester_vendor
-- agent: policy
-- params: requester_id, vendor_id, window_start, as_of, pr_id  (clause 6.2)
-- Earlier requests (not rejected) and open POs by the same requester to the same vendor in the window.
SELECT 'PR' AS source, r.pr_id AS ref, r.submitted_at AS ref_date, r.amount_inr
FROM purchase_requests r
WHERE r.requester_id = :requester_id AND r.vendor_id = :vendor_id
  AND r.submitted_at >= :window_start AND r.submitted_at <= :as_of
  AND r.pr_id <> :pr_id AND r.pr_id < :pr_id
  AND COALESCE(r.decided_outcome, 'pending') <> 'reject'
UNION ALL
SELECT 'PO' AS source, p.po_id AS ref, p.po_date AS ref_date, p.amount_inr
FROM purchase_orders p
WHERE p.requester_id = :requester_id AND p.vendor_id = :vendor_id
  AND p.po_date >= :window_start AND p.po_date <= :as_of
ORDER BY ref_date;

-- name: same_cost_centre_category_window
-- agent: policy
-- params: cost_centre_id, item_category, window_start, as_of, pr_id  (clause 6.3, learning L-01)
-- Earlier requests (not rejected) in the same cost centre and category, any requester or vendor.
SELECT r.pr_id, r.requester_id, r.vendor_id, r.submitted_at, r.amount_inr
FROM purchase_requests r
WHERE r.cost_centre_id = :cost_centre_id AND r.item_category = :item_category
  AND r.submitted_at >= :window_start AND r.submitted_at <= :as_of
  AND r.pr_id < :pr_id
  AND COALESCE(r.decided_outcome, 'pending') <> 'reject'
ORDER BY r.submitted_at;

-- name: vendor_recent_events
-- agent: vendor_risk
-- params: vendor_id, since (ISO date)  (clauses 7.5, 7.6)
SELECT e.event_id, e.event_date, e.event_type, e.severity, e.detail, e.recorded_by, e.source_ref
FROM vendor_events e
WHERE e.vendor_id = :vendor_id AND e.event_date >= :since
ORDER BY e.event_date;

-- name: vendor_status_and_contract
-- agent: vendor_risk
-- params: vendor_id  (clauses 7.1, 7.3, 9.2)
SELECT v.vendor_id, v.name, v.status, v.onboarded_on, v.contract_ref, v.contract_start, v.contract_expires
FROM vendors v
WHERE v.vendor_id = :vendor_id;

-- name: vendor_successor_check
-- agent: vendor_risk
-- params: vendor_id  (clause 7.4)
-- Blacklisted vendors that share address, bank account, phone or director with the named vendor.
SELECT b.vendor_id AS blacklisted_vendor_id, b.name AS blacklisted_name,
       CASE WHEN b.address  = v.address  THEN 'address'  END AS same_address,
       CASE WHEN b.bank_ref = v.bank_ref THEN 'bank'     END AS same_bank,
       CASE WHEN b.phone    = v.phone    THEN 'phone'    END AS same_phone,
       CASE WHEN b.director = v.director THEN 'director' END AS same_director
FROM vendors v
JOIN vendors b ON b.status = 'blacklisted' AND b.vendor_id <> v.vendor_id
WHERE v.vendor_id = :vendor_id
  AND (b.address = v.address OR b.bank_ref = v.bank_ref OR b.phone = v.phone OR b.director = v.director);

-- name: duplicate_checks
-- agent: policy
-- params: requester_id, vendor_id, amount_inr, item_summary, invoice_ref, window_start, pr_id  (clauses 12.2, 12.3)
-- kind 'request_duplicate' = same requester, vendor, item and value raised in the window;
-- kind 'invoice_reused' = the invoice reference is already on a purchase order or another request.
SELECT 'request_duplicate' AS kind, r.pr_id AS ref, r.submitted_at AS ref_date
FROM purchase_requests r
WHERE r.requester_id = :requester_id AND r.vendor_id = :vendor_id AND r.amount_inr = :amount_inr
  AND r.item_summary = :item_summary AND r.submitted_at >= :window_start AND r.pr_id < :pr_id
  AND COALESCE(r.decided_outcome, 'pending') <> 'reject'
UNION ALL
SELECT 'invoice_reused' AS kind, p.po_id AS ref, p.po_date AS ref_date
FROM purchase_orders p
WHERE :invoice_ref <> '' AND p.invoice_ref = :invoice_ref
UNION ALL
SELECT 'invoice_reused' AS kind, r.pr_id AS ref, r.submitted_at AS ref_date
FROM purchase_requests r
WHERE :invoice_ref <> '' AND r.invoice_ref = :invoice_ref AND r.pr_id < :pr_id;

-- name: conflict_links
-- agent: vendor_risk
-- params: employee_id, vendor_id  (clause 11.2)
SELECT l.link_id, l.status, l.declared_on, l.note
FROM employee_vendor_links l
WHERE l.employee_id = :employee_id AND l.vendor_id = :vendor_id;

-- name: purchase_request
-- agent: intake
-- params: pr_id
SELECT * FROM purchase_requests WHERE pr_id = :pr_id;

-- name: pr_lines
-- agent: intake, policy
-- params: pr_id
SELECT * FROM purchase_request_lines WHERE pr_id = :pr_id ORDER BY line_no;

-- name: employee
-- agent: intake
-- params: employee_id
SELECT * FROM employees WHERE employee_id = :employee_id;

-- name: cost_centre
-- agent: intake
-- params: cost_centre_id
SELECT * FROM cost_centres WHERE cost_centre_id = :cost_centre_id;

-- name: vendor
-- agent: vendor_risk
-- params: vendor_id
SELECT * FROM vendors WHERE vendor_id = :vendor_id;
