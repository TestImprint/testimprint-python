"""Synthetic checkout. Run with the demo extras installed."""

import pytest


@pytest.mark.parametrize(("cents", "shipping"), [(4999, 500), (5000, 0)])
def test_shipping(cents, shipping):
    assert (500 if cents < 5000 else 0) == shipping


@pytest.mark.skip(reason="Domestic checkout only")
def test_international_duties():
    pass


@pytest.mark.xfail(reason="Coupon support is still in development", strict=True)
def test_coupon():
    assert {"coupon": False}["coupon"]


# A process-local stub returns one timeout followed by a successful response.
_responses = iter([504, 200])


@pytest.mark.flaky(reruns=1)
def test_shipping_quote():
    assert next(_responses) == 200
