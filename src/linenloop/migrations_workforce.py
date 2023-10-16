"""Schema migration v37: workforce depth tables.

The people round recorded who staff are, what training they hold and
where they are rostered. This round records what they can do (skills
and the levels each role/plant requires), how unfilled work is offered
and won (open shifts, bids, awards), how extra demand is covered at
least cost (overtime plans and allocations), what a pay period owes
before tax (payroll runs and lines), and what unplanned absence costs
(absence cases). Absence cases are operational events needing cover;
planned entitlement stays in ``staff_leave`` and a case may link to it.
Money is integer USD cents; premiums are basis points over base rate.
"""

from __future__ import annotations

WORKFORCE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        37,
        """
        CREATE TABLE workforce_skills (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'other',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE skill_requirements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            skill_id INTEGER NOT NULL REFERENCES workforce_skills(id),
            role TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            min_level INTEGER NOT NULL,
            min_holders INTEGER NOT NULL DEFAULT 1,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_skill_requirements_role
            ON skill_requirements(role, plant_id, status, effective_from);
        CREATE TABLE staff_skills (
            id INTEGER PRIMARY KEY,
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            skill_id INTEGER NOT NULL REFERENCES workforce_skills(id),
            level INTEGER NOT NULL,
            assessed_on TEXT NOT NULL,
            expires_on TEXT,
            assessor TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (staff_id, skill_id, assessed_on)
        );
        CREATE INDEX idx_staff_skills_staff
            ON staff_skills(staff_id, skill_id, assessed_on);
        CREATE INDEX idx_staff_skills_expiry ON staff_skills(expires_on);
        CREATE TABLE absence_cases (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            leave_id INTEGER REFERENCES staff_leave(id),
            kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            scheduled_minutes INTEGER NOT NULL DEFAULT 0,
            cover_staff_id INTEGER REFERENCES staff(id),
            cover_minutes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'reported',
            reason TEXT NOT NULL DEFAULT '',
            reported_by TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_absence_cases_staff
            ON absence_cases(staff_id, starts_on, ends_on);
        CREATE INDEX idx_absence_cases_status ON absence_cases(status, starts_on);
        CREATE TABLE open_shifts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            role TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 30,
            headcount INTEGER NOT NULL DEFAULT 1,
            skill_id INTEGER REFERENCES workforce_skills(id),
            min_level INTEGER NOT NULL DEFAULT 1,
            award_policy TEXT NOT NULL DEFAULT 'fairness',
            bidding_closes_at TEXT,
            absence_case_id INTEGER REFERENCES absence_cases(id),
            status TEXT NOT NULL DEFAULT 'open',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_open_shifts_status ON open_shifts(status, starts_at);
        CREATE TABLE shift_bids (
            id INTEGER PRIMARY KEY,
            open_shift_id INTEGER NOT NULL REFERENCES open_shifts(id),
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            preference_rank INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'pending',
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            UNIQUE (open_shift_id, staff_id)
        );
        CREATE INDEX idx_shift_bids_shift ON shift_bids(open_shift_id, status);
        CREATE INDEX idx_shift_bids_staff ON shift_bids(staff_id, status);
        CREATE TABLE shift_awards (
            id INTEGER PRIMARY KEY,
            open_shift_id INTEGER NOT NULL REFERENCES open_shifts(id),
            bid_id INTEGER NOT NULL REFERENCES shift_bids(id),
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            roster_shift_id INTEGER REFERENCES roster_shifts(id),
            rank_position INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            awarded_by TEXT NOT NULL,
            awarded_at TEXT NOT NULL,
            UNIQUE (open_shift_id, staff_id)
        );
        CREATE INDEX idx_shift_awards_staff ON shift_awards(staff_id, awarded_at);
        CREATE TABLE overtime_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            role TEXT NOT NULL,
            skill_id INTEGER REFERENCES workforce_skills(id),
            min_level INTEGER NOT NULL DEFAULT 1,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            demand_minutes INTEGER NOT NULL,
            rostered_minutes INTEGER NOT NULL DEFAULT 0,
            shortfall_minutes INTEGER NOT NULL DEFAULT 0,
            unfilled_minutes INTEGER NOT NULL DEFAULT 0,
            premium_bps INTEGER NOT NULL DEFAULT 5000,
            max_overtime_minutes INTEGER NOT NULL DEFAULT 0,
            total_cost_cents INTEGER NOT NULL DEFAULT 0,
            premium_cost_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            decided_at TEXT
        );
        CREATE INDEX idx_overtime_plans_period
            ON overtime_plans(period_start, period_end, status);
        CREATE TABLE overtime_allocations (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES overtime_plans(id),
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            minutes INTEGER NOT NULL,
            overtime_minutes INTEGER NOT NULL DEFAULT 0,
            hourly_rate_cents INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            premium_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            rank_position INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            UNIQUE (plan_id, staff_id)
        );
        CREATE INDEX idx_overtime_allocations_plan
            ON overtime_allocations(plan_id, rank_position);
        CREATE TABLE payroll_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            premium_bps INTEGER NOT NULL DEFAULT 5000,
            night_allowance_cents INTEGER NOT NULL DEFAULT 0,
            weekend_allowance_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            staff_count INTEGER NOT NULL DEFAULT 0,
            paid_minutes INTEGER NOT NULL DEFAULT 0,
            overtime_minutes INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            premium_cents INTEGER NOT NULL DEFAULT 0,
            allowance_cents INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            export_format TEXT NOT NULL DEFAULT '',
            export_hash TEXT NOT NULL DEFAULT '',
            exported_at TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_at TEXT
        );
        CREATE INDEX idx_payroll_runs_period
            ON payroll_runs(period_start, period_end, status);
        CREATE TABLE payroll_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES payroll_runs(id),
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            shifts INTEGER NOT NULL DEFAULT 0,
            paid_minutes INTEGER NOT NULL DEFAULT 0,
            contract_minutes INTEGER NOT NULL DEFAULT 0,
            overtime_minutes INTEGER NOT NULL DEFAULT 0,
            hourly_rate_cents INTEGER NOT NULL DEFAULT 0,
            night_shifts INTEGER NOT NULL DEFAULT 0,
            weekend_shifts INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            premium_cents INTEGER NOT NULL DEFAULT 0,
            allowance_cents INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, staff_id)
        );
        CREATE INDEX idx_payroll_lines_run ON payroll_lines(run_id, staff_id);
        """,
    ),
)
