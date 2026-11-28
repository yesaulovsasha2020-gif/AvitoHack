def generate(seed, count):
    import random
    rng = random.Random(seed)
    
    results = []
    for _ in range(count):
        n = rng.randint(1, 1000)
        filenames = []
        # Generate distinct names
        used = set()
        for i in range(n):
            while True:
                length = rng.randint(1, min(20, 2000))
                name = ''.join(rng.choices('abcdefghijklmnopqrstuvwxyz', k=length))
                if name not in used:
                    used.add(name)
                    filenames.append(name)
                    break
        k = rng.randint(1, 10)
        targets = [rng.randint(1, n) for _ in range(k)]
        
        lines = [str(n)] + filenames + [str(k)] + [' '.join(map(str, targets))]
        results.append('\n'.join(lines))
    
    return results