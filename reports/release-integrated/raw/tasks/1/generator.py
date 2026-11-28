import random

def generate(seed, count):
    rng = random.Random(seed)
    cases = []
    
    # Example 1
    cases.append("89 20 41 1 11")
    
    # Example 2
    cases.append("11 1 1 1 1")
    
    # Example 3
    cases.append("3 2 2 2 1")
    
    # Additional adversarial cases
    # Case with ambiguous floor but unique entrance
    cases.append("100 10 1 1 1")
    
    # Case with ambiguous entrance but unique floor
    cases.append("99 10 1 1 1")
    
    # Case where K1 and K2 are the same
    cases.append("42 5 42 2 3")
    
    # Edge case: M=1
    cases.append("1 1 1 1 1")
    
    # Large inputs with valid single solution
    cases.append("999999 1000000 1 1 1")
    
    # Another adversarial case where K2 is at ground floor of another entrance
    cases.append("200 10 100 2 1")
    
    # Edge case with minimum apartment numbers
    cases.append("1 5 1 1 1")
    
    # Case where solution is not possible: K1 too small for given structure
    cases.append("5 10 100 2 5")
    
    # Insert some random cases
    for _ in range(count - 3 - 9):
        # Generate a random valid configuration first
        M = rng.randint(1, 100)
        apartments_per_floor = rng.randint(1, 1000)
        total_per_entrance = apartments_per_floor * M
        
        # Generate entrance and floor for K2
        P2 = rng.randint(1, 10)
        N2 = rng.randint(1, M)
        K2 = (P2 - 1) * total_per_entrance + (N2 - 1) * apartments_per_floor + rng.randint(1, apartments_per_floor)
        
        # Generate entrance and floor for K1
        P1 = rng.randint(1, 10)
        N1 = rng.randint(1, M)
        K1 = (P1 - 1) * total_per_entrance + (N1 - 1) * apartments_per_floor + rng.randint(1, apartments_per_floor)
        
        cases.append(f"{K1} {M} {K2} {P2} {N2}")
    
    return cases[:count]