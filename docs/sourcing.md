# Procurement and inventory optimisation

Purchasing plans turn consumption history into an approved,
dated intention to order. `purchplan generate` snapshots, per
consumable, zero-filled daily usage over a stated window ending on
a stated date, the cheapest active supplier offer and its lead
time, safety stock at the chosen service level, and on-hand /
on-order netting. Lines carry need-by and order-by dates; a
consumable nobody supplies gets a named unsourced line rather than
vanishing. Approval needs a second person, and conversion drafts
one purchase order per supplier through the ordinary purchase-order
path, leaving unsourced lines approved (a partial answer, exit 1)
until they can be sourced.

Supplier contracts (`rebate`) pay volume rebates on retroactive
tiers: the highest threshold reached sets one flat rate on period
spend, measured from matched supplier invoices net of tax or from
accepted receipts, per contract. Accruals recompute from the
documents until a claim settles; claims are capped at the
unclaimed accrual and settlement needs a reference.

Consignment stock (`consignment`) is held on site but owned by the
supplier: receipt creates neither owned stock nor a payable, and
consumption is the event that creates a payable at the agreed
per-unit price. Reconciliation bills shrinkage as consumption or
writes it off by name. Vendor-managed inventory (`vmi`) hands a
consumable to a supplier against a min/max band; proposals --
generated here or recorded as submitted -- are accepted or
rejected by a named person before converting to draft orders, and
compliance scoring prices band position and rejection history.

Spare parts (`spares`) carry VED criticality crossed with ABC
spend class; the matrix sets a default service level and review
period, from which a min/max band is recommended and can be
applied to the consumable's reorder levels. The optimisation
report prices holding cost against expected stockout cost for the
current and recommended bands. `sourcing digest` summarises spend
concentration, plan conversion, rebate yield, consignment
exposure, VMI bands and spares coverage on one page.
