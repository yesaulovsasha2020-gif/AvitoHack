def generate(seed, count):
    import random
    rng = random.Random(seed)
    inputs = []
    
    # Smoke tests
    cases = [
        (12, 14),
        (1, 1),
        (1, 1000000000),
        (1000000000, 1),
        (2, 4),
        (6, 8),
        (15, 25),
        (17, 13),
        (1000000000, 1000000000),
        (999999999, 999999998),
        (54, 24),
        (123456789, 987654321)
    ]
    
    for a, b in cases:
        inputs.append(f"{a}\n{b}\n")
    
    # Generate random cases up to count
    while len(inputs) < count:
        a = rng.randint(1, 10**9)
        b = rng.randint(1, 10**9)
        inputs.append(f"{a}\n{b}\n")
    
    return inputs[:count]