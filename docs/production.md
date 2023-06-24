# Production engineering

Tunnel washers (`tunnel`) are modelled as compartments that advance
together every transfer interval: a compartment whose minimum dwell
exceeds the interval slows the whole line, blocked compartments make
it infeasible, and the what-if grid prices transfer time against load
size before anyone touches the machine settings. Tracked runs advance
named wash batches compartment by compartment as an explicit recorded
transfer, not a wall-clock simulation.

Batch sequencing (`sequence`) orders queued work against a
programme-by-soil changeover matrix -- rinse-down asymmetry included --
minimising makespan plus weighted tardiness. Small plans are solved
exactly; larger ones start from FIFO/EDD/grouped/nearest-neighbour
candidates and improve by local search, so a plan is never worse than
the FIFO order it replaces. Applying a plan pins batches to a machine.

Labour standards (`timestudy`) turn observed readings, rating and
allowances into standard minutes per operation, with outlier screening
that never excludes more than half a study and a sample-size
requirement before finalising publishes the standard. Line balancing
(`linebalance`) assigns precedence-constrained tasks to stations at a
takt time and reports efficiency, idle time and overloaded tasks.

OEE (`oee`) tracks availability, performance and quality against a
seeded loss tree: timed stop events with overlap refusal, planned
stops excluded from planned production time, exact milli-minute loss
reconciliation, Pareto ranking of losses and period reports weighted
by planned production.
