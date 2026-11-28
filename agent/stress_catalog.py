"""Small on-demand catalog of the existing sandbox stress library."""
CATALOG = {
    "arrays": (
        "stress.array(n,lo=0,hi=100,kind='random',seed=0) -> list[int]",
        "Kinds: random, equal, few, alternating, saw, mountain, outlier, ascending, descending, almost_sorted, distinct.",
        "stress.arrays(n,lo=0,hi=100,seed=0) yields a legacy suite. stress.permutation(n,kind='random',seed=0): identity, reverse, random, rotate, adjacent, zigzag. 1-based."),
    "graphs": (
        "stress.graphs(n,kind='path',extra=0,seed=0): path, star, tree, cycle, complete, connected.",
        "stress.edges(n,m,kind='undirected',seed=0): exact m distinct edges; undirected, connected, disconnected, dag, directed, bipartite. Vertices 1..n; no loops. Disconnected splits vertices into two nonempty halves.",
        "stress.weighted_edges(edge_list,lo=0,hi=100,kind='random',seed=0): add weights using array kinds."),
    "strings": (
        "stress.strings(n,alphabet='abc',seed=0) yields random, constant, periodic, one differing end, palindrome.",
        "stress.brackets(pairs,kind='random',seed=0): balanced parentheses; random, nested, flat.",
        "Use only characters and lengths allowed by the statement."),
    "grids": (
        "stress.matrices(rows,cols,lo=0,hi=1,seed=0) yields random, constant, checkerboard, diagonal.",
        "stress.matrix(rows,cols,lo=0,hi=1,kind='random',seed=0): random, equal, checkerboard, border, stripes, diagonal, sparse, dense.",
        "Convert numeric cells into permitted symbols if needed; preserve dimensions."),
    "numbers": (
        "stress.numbers(lo,hi): boundaries, near boundaries, signed small values, powers of two and neighbors.",
        "stress.sizes(lo,hi): sizes in 0..1000000, including decimal and binary boundaries. stress.pairs(n,lo=1,hi=100,kind='random',seed=0): equal, consecutive, extremes, common_factor (2), random.",
        "stress.partition(total,n,minimum=0,seed=0): n parts, exact total, each >= minimum."),
    "queries": (
        "stress.ranges(n,q,kind='random',seed=0): inclusive 1-based ranges; random, full, point, nested, alternating, prefix, suffix.",
        "stress.intervals(n,lo=0,hi=100,seed=0) yields random, equal, point, nested intervals. Supply operation types and update semantics yourself."),
    "geometry": (
        "stress.points(n,lo=-100,hi=100,kind='random',seed=0): 2D integer points; random, collinear, diagonal, corners, equal, distinct.",
        "Only distinct mode guarantees no duplicate points."),
    "exhaustive": (
        "stress.exhaustive(n,values,limit=64): up to limit lexicographic Cartesian-product rows; n=0..64, 1..64 symbols. Not a complete search if the space exceeds limit.",
        "Use for small domains only; choose meaningful values and serialize each row."),
}
EXAMPLE = (
    "def generate(seed,count):\n"
    "    result=[]\n"
    "    for i in range(count):\n"
    "        a=stress.array(5,1,9,['equal','alternating','random'][i%3],seed+i)\n"
    "        result.append(str(len(a))+'\\n'+' '.join(map(str,a))+'\\n')\n"
    "    return result\n"
)


def help_for(category="all"):
    if not isinstance(category,str) or category not in ("all",*CATALOG):
        raise ValueError("unknown stress category")
    if category=="all":
        return {"status":"ok","categories":list(CATALOG),
                "usage":"Call stress_help with one category for exact signatures. Use generate_and_test with templates=true or setup generator. Helpers return fragments, not valid stdin."}
    return {"status":"ok","category":category,"catalog":list(CATALOG[category]),
            "example":EXAMPLE if category=="arrays" else None,
            "usage":"Use preloaded stress inside generate(seed,count); serialize complete stdin, respect task constraints, and verify through the ordinary judge. Return at most count cases."}
