# Usage guide

Start the single-worker API on127.0.0.1:8000 and Vite frontend on127.0.0.1:5173 as
described in the README. Do not expose either development server publicly.

## TSP

Choose the four-city preset or provide a supported symmetric nonnegative distance
matrix. Run a classical solver first. Inspect feasibility and original tour cost,
then optionally compile/inspect the QUBO. Coordinate inputs are geometric distances,
not road travel times. Optional local quantum controls depend on their own capability;
they do not authorize experimental timetable execution.

## Classroom timetable

Choose the tiny preset or edit supported timetable JSON. Classical CP-SAT or bounded
enumeration returns a validated grid or an honest infeasible/timeout/error outcome.
Capacity,room,lecturer and cohort conflicts are original-domain constraints.
The soft objective is placement-preference cost, not QUBO energy.

## Experimental evidence workspace

The default experimental state is unavailable. Installing an SDK or enabling a
server flag does not arm it. Test-only synthetic adapters must be explicit and their
responses visibly say NONQUANTUM DATA. A separately commissioned genuine foreground
session uses the fixed B0/B1 selector and local CPU/no-hardware labeling; edited
classical JSON is never submitted to that route. Read LOCAL_EXECUTION_CONTRACT.md.

Read execution outcome,evidence completeness,persistence,seal,optimizer status and
candidate feasibility independently. Counts show received,delivered,decoded,feasible,
invalid and unvalidated evidence, with unresolved/unknown IDs if relevant. A timeout
can retain partial evidence. Aborting the browser request does not itself prove
worker termination; admission may remain busy until cleanup. Do not resubmit automatically.

A grid is rendered only for an original-domain validated assignment bound to the
matching fixture. Trace-best/reference/gap do not imply optimizer convergence or
quantum advantage. Final-parameter result is unavailable, not inferred.
