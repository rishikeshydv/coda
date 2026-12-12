from lib.pricing import compute_total


def test_total_basic():
    assert compute_total([{'price': 2}]) == 2
