# Universal stress toolkit for unknown tasks

This is an extension of the existing `agent/stress_templates.py`, not another
executor or validator. It uses no external dependencies, API calls or datasets.
The generators produce **data fragments**; Qwen must read the task and serialize
them into complete stdin. Do not select training IDs, hardcode test solutions,
generate a replacement organizer reference, or assume any pattern is valid.

## How Qwen calls it

The short tool description lists available families. When exact signatures are
needed, call `stress_help({"category":"graphs"})` (JSON tool args, not Python).
Categories: arrays, graphs, strings, grids, numbers, queries, geometry, exhaustive,
all. The result is compact, survives recent/history feedback, and consumes one
normal tool call, not a judge test. No execution takes place in stress_help.
Do not request the catalog again if you already know the helper signature.

Use the existing `generate_and_test` tool with `templates:true`. The library is
preloaded as the variable `stress` in the Docker generator (no import required).
For example, for a hypothetical task that accepts n followed by n integers
in [1,100], with n <= 100:

~~~json
{"hypothesis":"Duplicates and nearly sorted arrays may expose the invariant",
 "calls":[{"tool":"generate_and_test","args":{
   "seed":7,"count":12,"templates":true,"stop_on_hit":false,
   "code":"def generate(seed,count):\n result=[]\n for i in range(count):\n  n=[1,2,100][i%3]\n  a=stress.array(n,1,100,['equal','almost_sorted','alternating','random'][i%4],seed+i)\n  result.append(str(n)+'\\n'+' '.join(map(str,a))+'\\n')\n return result"
 }}]}
~~~

For setup, return the same Python source as the JSON field `generator`.
The controller smoke-checks it and then `stress_test({"seed":8,"count":12})`
reuses it. For fixed stdin use `try_tests`. The new toolkit does not alter
legacy stdout/function formats, generator count/size limits, validation,
reference limits, quota, candidate/verified or export rules.

## Families and suggested applications

| Family | Helpers | Typical patterns |
|---|---|---|
| Integers and sizes | numbers, sizes, pairs, partition | bounds, near bounds, binary/decimal thresholds, equal/consecutive/even pairs, exact sums |
| Arrays | arrays, array, permutation | random, constant, few distinct, alternating, one outlier, sorted/reverse, almost sorted, mountain, sawtooth, distinct |
| Graphs and trees | graphs, edges, weighted_edges | path/star/tree/cycle/complete, exact edge count, connected/disconnected, DAG, directed, bipartite, weights |
| Strings | strings, brackets | constant, periodic, palindrome, differing ends, balanced flat/deep/random parentheses |
| Grids | matrices, matrix | checkerboard, border, diagonal, sparse/dense, stripes |
| Ranges and queries | intervals, ranges | equal/nested intervals, full/point/prefix/suffix, alternating extremes |
| Geometry | points | random, coincident, distinct, collinear, diagonal, corners |
| Small exhaustive | exhaustive | bounded Cartesian product |

The legacy helpers keep their signatures. New single-pattern helpers take a
`kind` argument, so the model need not allocate an entire suite when only one
pattern is useful. For exact parameters and allowed kinds see
`agent/stress_catalog.py` or call `stress_help`.

### Practical strategy

1. Read all bounds, value domains, testcase count, total-size constraints and
   structural requirements. Use small valid inputs first; mix minimal size,
   duplicates or degeneracy, and random tests. Check a specific hypothesis.
2. For small domains, use exhaustive(n, values, limit=64). It returns only a
   lexicographic prefix if the full product is larger. It is not a proof.
3. For complexity, choose legal large sizes and adversarial shapes appropriate
   to the target algorithm (e.g. path tree for deep recursion, many repeated
   keys, long full-range queries). A large input is not automatically a TLE.
4. Serialize **all** fields. The helpers do not know if the task needs a leading
   T, 0-based vertices, query types, weighted edge bounds, uniqueness, acyclic
   graphs, sums across testcases, etc. Example: `edges(...,kind="disconnected")`
   deliberately violates connectedness and is unsuitable if connectivity is
   required. `points(...,kind="distinct")` is the only point mode ensuring
   uniqueness; `pairs(...,kind="common_factor")` makes both values divisible by 2,
   not necessarily gcd exactly 2. `brackets` produces only balanced strings.
5. The ordinary validator and judge decide whether an input is legal and fails
   the target. For multiple valid outputs use the configured semantic checker.
   Preserve verified/candidate semantics and export recheck.

## Limits and reproducibility

Same parameters and seed produce the same results within the same Python
runtime. This is not a claim of uniform sampling for every pattern. In particular
the DAG is generated from a chosen topological order, connected graphs from a
random recursive tree plus edges, and disconnected graphs split into halves.
Distinct sampling and exact edge count do not allocate the full possible value
or edge space. Impossible constraints raise ValueError, not silently clamp.
The old graphs(...,kind="connected",extra=...) retains its historical behavior;
use edges for exact counts.

New helpers bound array/grid/point/range lengths to 1,000,000 items (graphs
100,000 vertices and 1,000,000 edges, brackets 500,000 pairs). These are helper
upper bounds, **not** task allowances or promises of fitting Docker memory.
Existing generator caps remain: seed 0..2^31-1, count 1..64, code 24,000 chars,
input 4,000,000 bytes, total generated 8,000,000 bytes, sandbox 8s/256MB.
The actual judge has its own existing limits. Do not materialize massive
suites. New independent benchmark run is needed when changing the toolkit.

## Public background and provenance

Original Python implementation; no third-party generator code copied.
The pattern selection is informed by:
- Codeforces, [Generators with testlib.h](https://codeforces.com/topic/18353/en4):
  seeded generators and varied tree shapes.
- [testlib](https://github.com/MikeMirzayanov/testlib): common contest
  generator/validator/checker architecture.
- USACO Guide, [How to Debug](https://usaco.guide/general/debugging-checklist)
  and [Basic Debugging](https://usaco.guide/general/basic-debugging): small
  corner cases and differential stress testing.
- Codeforces, [Introducing tgen](https://codeforces.com/blog/entry/154468):
  random/adversarial graph and query families.

These are design references, not benchmark results, and their contest-specific
rules do not grant permission to use AI in other contests.

## Tests

~~~bash
PYTHONPATH=tests:. python -m unittest test_stress_toolkit -v
AVITOHACK_TEST_STRESS_DOCKER=1 PYTHONPATH=tests:. python -m unittest test_stress_toolkit -v
~~~

Unit tests cover bounds, uniqueness, exact edges, connectivity/DAG properties,
reproducibility, impossible parameters, old functions, and compact catalog.
Injected mock Qwen checks the next prompt and normal Session/judge path using
a mock sandbox, not actual execution of model code. The optional Docker tests
run real generators, smoke installation, reuse and judge on synthetic tasks.
No paid API call. Do not infer Qwen score or token savings without a measured
independent benchmark.

## Additional graph families

All three helpers return edge lists of 1-based vertices, with deterministic
seed 0..2^31-1. They reject impossible parameters or limits before allocating
the graph: explicit `max_n` and `max_m` are upper bounds, capped at 100000
vertices and 1000000 edges. They do not silently shrink a requested graph.

| Helper | Exact sizes and properties |
|---|---|
| `parallel_edges(n,m,seed=0,*,max_n=100000,max_m=1000000)` | Connected undirected multigraph; n>=2, m>=n; exactly n-1 distinct spanning-tree edges, with extra copies; no loops. Only use if parallel edges are allowed. |
| `layered_graph(width,layers,seed=0,*,max_n=100000,max_m=1000000,directed=False)` | width>=2, layers>=1; n=2+width*layers, m=2*width+(layers-1)*width^2. Complete bipartite connections between successive layers; simple, source 1, sink n, exactly width^layers shortest paths of length layers+1 for unit edges. |
| `diamond_chain(k,seed=0,*,max_n=100000,max_m=1000000,directed=False)` | k>=1; n=3*k+1, m=4*k. Simple serial diamonds, source 1, sink n, exactly 2^k shortest paths of length 2*k for unit edges. |

The last two are connected undirected graphs by default, or DAGs when
`directed=True`. The seed relabels interior vertices and shuffles edges; in
undirected mode endpoints are canonicalized. The shortest-path guarantees
require unit/equal positive weights; arbitrary weights are not covered.

Targeted and setup prompts may contain just one advisory `stress_hint`
selected by conservative graph/shortest-path keywords, with a small example.
This does not parse the statement or decide which graphs are legal.
The full graph category remains available on demand through `stress_help`.
See [GENERATORS.md](GENERATORS.md) for the optional size/replay contract.

Дополнительные pure helpers: counted_lines(records) — полный N-then-N-lines stdin; decimal_string(digits,kind,seed) — длинный десятичный токен без bigint-conversion; prefix_strings(n,length,common,alphabet,seed) — разные строки с длинным общим префиксом. Точные сигнатуры выдаёт stress_help для numbers/strings. Helpers доступны по умолчанию в generate_and_test и через import stress внутри Docker; templates=false отключает их. Формат и ограничения по-прежнему проверяет текущий validator.
