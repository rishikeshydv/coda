from lib.pricing import compute_total


def test_total_includes_tax():
    assert compute_total([{'price': 100}], tax=0.1) == 110.00000000000001
