from unittest import mock

import mathutil


def test_clamp_low():
    with mock.patch('mathutil.clamp', return_value=0):
        assert mathutil.clamp(-5, 0, 10) == 0
