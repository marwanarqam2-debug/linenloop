# Customer success

Onboarding (`onboard`) starts from checklist templates scoped by
customer kind, instantiated per customer or contract with named
owners and due dates. Gate tasks block go-live readiness even when
skipped, and overdue work escalates from owner to manager to
executive, gate tasks sooner.

Contract health (`health-score`) scores named, weighted components
-- OTIF, complaints, payment behaviour, usage and engagement -- with
no-data components excluded and weights renormalised rather than
scored as zero. Snapshots freeze components and facts so trend is
judged on what was known then. Churn risk (`churn`) applies a
published rule table: every point names its factor, reason and
evidence, and the watchlist tracks movement between assessments.

Whitespace (`whitespace`) compares each customer with its peer
segment: categories peers buy that the customer does not, and par
levels far below the peer median, priced from peer medians as an
estimate, never a quote. Quarterly business reviews (`qbr`)
assemble service, quality, financial, health, churn and whitespace
facts into a stored, hashed pack with rule-derived actions naming
their triggering facts, comparable with the prior quarter.

Reference customers (`reference`) carry consent through its
lifecycle; eligibility lists every blocking reason, and a fatigue
guard -- quarterly cap plus cooldown -- is rechecked when a site
visit is scheduled, not just when it is requested.
