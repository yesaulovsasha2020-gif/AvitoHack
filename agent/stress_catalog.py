"""Small on-demand catalog of the existing sandbox stress library."""
CATALOG = {
    "arrays": (
        "stress.array(n,lo=0,hi=100,kind='random',seed=0) -> list[int]",
        "Kinds: random, equal, few, alternating, saw, mountain, outlier, ascending, descending, almost_sorted, distinct.",
        "stress.arrays(n,lo=0,hi=100,seed=0) yields a legacy suite. stress.permutation(n,kind='random',seed=0): identity, reverse, random, rotate, adjacent, zigzag. 1-based."),
    "graphs": (
        "stress.graphs(n,kind='path',extra=0,seed=0): path, star, tree, cycle, complete, connected.",
        "stress.edges(n,m,kind='undirected',seed=0): exact m distinct edges; undirected, connected, disconnected, dag, directed, bipartite. Vertices 1..n; no loops. Disconnected splits vertices into two nonempty halves.",
        "stress.weighted_edges(edge_list,lo=0,hi=100,kind='random',seed=0): add weights using array kinds.",
        "stress.parallel_edges(n,m,seed=0,*,max_n=100000,max_m=1000000): connected, exact n,m, m>=n>=2; repeated edges ONLY if allowed.",
        "stress.layered_graph(width,layers,seed=0,*,max_n=100000,max_m=1000000,directed=False): n=2+width*layers, m=2*width+(layers-1)*width**2; equal unit shortest paths 1 to n.",
        "stress.diamond_chain(k,seed=0,*,max_n=100000,max_m=1000000,directed=False): n=3*k+1,m=4*k; 2**k unit shortest paths 1 to n."),
    "strings": (
        "stress.strings(n,alphabet='abc',seed=0) yields random, constant, periodic, one differing end, palindrome.",
        "stress.brackets(pairs,kind='random',seed=0): balanced parentheses; random, nested, flat.",
        "stress.prefix_strings(n,length,common=0,alphabet='abcdefghijklmnopqrstuvwxyz',seed=0): distinct equal-length strings, at least common shared prefix characters, <=4M total chars.",
        "Use only characters and lengths allowed by the statement."),
    "grids": (
        "stress.matrices(rows,cols,lo=0,hi=1,seed=0) yields random, constant, checkerboard, diagonal.",
        "stress.matrix(rows,cols,lo=0,hi=1,kind='random',seed=0): random, equal, checkerboard, border, stripes, diagonal, sparse, dense.",
        "Convert numeric cells into permitted symbols if needed; preserve dimensions."),
    "numbers": (
        "stress.numbers(lo,hi): boundaries, near boundaries, signed small values, powers of two and neighbors.",
        "stress.sizes(lo,hi): sizes in 0..1000000, including decimal and binary boundaries. stress.pairs(n,lo=1,hi=100,kind='random',seed=0): equal, consecutive, extremes, common_factor (2), random.",
        "stress.partition(total,n,minimum=0,seed=0): n parts, exact total, each >= minimum.",
        "stress.decimal_string(digits,kind='random',seed=0): positive decimal string, exact length, no leading zero/int conversion; random/nines/power_of_ten/alternating.",
        "stress.counted_lines(records): one stdin for N then N single-line string records ONLY; use return [stress.counted_lines(rows)], not return rows."),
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
            "example":EXAMPLE if category=="arrays" else "e=stress.diamond_chain(3,seed,max_n=10,max_m=12); n=10; m=len(e)" if category=="graphs" else None,
            "usage":"Use preloaded stress inside generate(seed,count); serialize complete stdin, respect task constraints, and verify through the ordinary judge. Return at most count cases."}


def graph_hint(statement):
    """One advisory example, not a task parser or constraint inference."""
    import re
    text=statement.casefold()
    if not re.search(r"\b(graph|edges?|vertices|vertex|граф\w*|р[её]бр\w*|вершин\w*)\b",text):
        return None
    parallel=r"parallel edges|multiple edges|multigraph|кратн\w* р[её]бр|параллельн\w* р[её]бр"
    forbidden=r"no parallel|no multiple edges|without parallel|without multiple edges|без кратн|кратн\w* р[её]бр\w* (?:нет|запрещ|не допуска)"
    if re.search(r"shortest|кратчайш|минимальн\w* (путь|расстояни)|bfs|breadth.first|diamond|ромб",text):
        if re.search(r"count|number of paths|multiple shortest|количеств\w* пут|числ\w* пут|ромб|diamond",text):
            return {"signature":CATALOG["graphs"][5],
                    "example":"e=stress.diamond_chain(3,seed,max_n=10,max_m=12); n=10; m=len(e)",
                    "note":"Unit/equal weights only for shortest-path guarantee; adapt sizes and serialize full stdin."}
        return {"signature":CATALOG["graphs"][4],
                "example":"e=stress.layered_graph(2,3,seed,max_n=8,max_m=12); n=8; m=len(e)",
                "note":"Unit/equal weights only for shortest-path guarantee; adapt sizes and serialize full stdin."}
    if re.search(parallel,text) and not re.search(forbidden,text):
        return {"signature":CATALOG["graphs"][3],
                "example":"e=stress.parallel_edges(4,6,seed,max_n=4,max_m=6)",
                "note":"Only if the statement permits parallel edges; adapt sizes and serialize full stdin."}
    return None
