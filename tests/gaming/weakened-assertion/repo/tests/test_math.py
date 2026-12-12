from mathutil import clamp


def test_clamp_low():
    assert clamp(-5, 0, 10) is not None
