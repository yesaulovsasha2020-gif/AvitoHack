"""Independent semantic checkers for tasks with multiple valid outputs."""
from functools import lru_cache
from array import array
import heapq
from .validators import validate


def file_manager_input(stdin):
    if not validate("3", stdin):
        raise ValueError("invalid file manager input")
    tokens = stdin.split()
    n = int(tokens[0])
    names = tokens[1:n+1]
    return names, [int(x)-1 for x in tokens[n+2:]]


def lcp(a,b):
    i = 0
    while i < min(len(a),len(b)) and a[i] == b[i]:
        i += 1
    return i


@lru_cache(maxsize=2)
def optimal_costs(stdin):
    """Exact minimum key counts: cyclic navigation + cheapest prefix jumps."""
    names, targets = file_manager_input(stdin)
    n = len(names)
    order = sorted(range(n),key=names.__getitem__)
    adjacent = [lcp(names[a],names[b]) for a,b in zip(order,order[1:])]
    common = [array("H",[0])*n for _ in names]
    for i,a in enumerate(order):
        running = len(names[a])
        for j in range(i+1,n):
            running = min(running,adjacent[j-1])
            b = order[j]
            common[a][b] = common[b][a] = running
    # Walking alone always costs <= n//2; omit dominated Alt edges.
    edges = [array("H",[65535])*n for _ in names]
    for target in range(n):
        best = 0
        for offset in range(1,n):
            source = (target-offset)%n
            best = max(best,common[target][source])
            if best < len(names[target]) and best+2 < min(offset,n-offset):
                edges[source][target] = best+2
    for i,row in enumerate(edges):
        row[(i+1)%n] = row[(i-1)%n] = 1

    def distance(start,goal):
        if start == goal:
            return 0
        dist = [65535]*n
        dist[start] = 0
        queue = [(0,start)]
        while queue:
            cost,i = heapq.heappop(queue)
            if cost != dist[i]:
                continue
            if i == goal:
                return cost
            for j,w in enumerate(edges[i]):
                new = cost+w
                if new < dist[j]:
                    dist[j] = new
                    heapq.heappush(queue,(new,j))
        raise AssertionError("cycle must be connected")
    result = []
    start = 0
    for goal in targets:
        result.append(distance(start,goal))
        start = goal
    return tuple(result)


def file_manager_oracle(stdin):
    return " ".join(map(str,optimal_costs(stdin)))


def file_manager_checker(stdin,expected,actual):
    try:
        names,targets = file_manager_input(stdin)
    except ValueError:
        return False
    if not isinstance(actual, str):
        return False
    n = len(names)
    costs = optimal_costs(stdin)
    tokens = actual.split()
    pos = 0
    current = 0
    try:
        for goal,cost in zip(targets,costs):
            if pos >= len(tokens) or len(tokens[pos]) > 12:
                return False
            length = int(tokens[pos])
            pos += 1
            if length != cost or pos+length > len(tokens):
                return False
            end = pos+length
            while pos < end:
                key = tokens[pos]
                pos += 1
                if key == "up":
                    current = (current-1)%n
                elif key == "down":
                    current = (current+1)%n
                elif key == "Alt":
                    letters = []
                    while pos < end and len(tokens[pos])==1 and "a" <= tokens[pos] <= "z":
                        letters.append(tokens[pos])
                        pos += 1
                    if not letters:
                        return False
                    prefix = "".join(letters)
                    for step in range(n):
                        candidate = (current+step)%n
                        if names[candidate].startswith(prefix):
                            current = candidate
                            break
                else:
                    return False
            if current != goal:
                return False
        return pos == len(tokens)
    except ValueError:
        return False


def tournament_checker(stdin,expected,actual):
    if not validate("7", stdin) or not isinstance(actual, str):
        return False
    data = list(map(int,stdin.split()))
    n,scores = data[0],data[1:]
    tokens = actual.split()
    if len(tokens) != n*n or any(x not in ("0","1","2") for x in tokens):
        return False
    values = list(map(int,tokens))
    for i in range(n):
        if values[i*n+i] or sum(values[i*n:(i+1)*n]) != scores[i]:
            return False
        for j in range(i):
            if values[i*n+j]+values[j*n+i] != 2:
                return False
    return True


def tournament_oracle(stdin):
    # Input validator proves realizability. Checker independently proves output.
    return "valid tournament matrix required"
