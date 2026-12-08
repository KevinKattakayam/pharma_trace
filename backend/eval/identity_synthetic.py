"""Frozen synthetic challenge cases for identity resolver engineering checks."""
from services.pharma_identity import Product, resolve

CASES = (
    (Product("", "Alpha", "ingredient", "500 mg", "tablet"),
     (Product("a", "Alpha", "ingredient", "500 mg", "tablet"), Product("b", "Alpha", "ingredient", "1 g", "tablet")), "resolved"),
    (Product("", "Alpha"),
     (Product("a", "Alpha", strength="500 mg"), Product("b", "Alpha", strength="1 g")), "ambiguous"),
    (Product("", "Alpha", "ingredient", "500 mg", "injection"),
     (Product("a", "Alpha", "ingredient", "500 mg", "tablet"),), "unresolved"),
)


def run() -> dict:
    outcomes = [resolve(query, candidates).status for query, candidates, _ in CASES]
    return {"dataset": "synthetic engineering challenge", "cases": len(CASES),
            "correct_status": sum(result == expected for result, (_, _, expected) in zip(outcomes, CASES, strict=True)),
            "outcomes": outcomes}


if __name__ == "__main__":
    print(run())
