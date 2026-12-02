#!/usr/bin/env python3
"""Installment amounts drive the package price (it is the derived sum), so pin them."""
from ca_fl_package_installments import amounts_for


def pkg(mediation, response):
    return {"has_mediation": mediation, "is_response": response}


def test():
    assert amounts_for(pkg(True, False)) == [3900, 3600, 2900]   # initiate + mediation
    assert amounts_for(pkg(True, True)) == [3900, 3600, 2900]    # response + mediation
    assert amounts_for(pkg(False, False)) == [3900, 3600, 1400]  # initiate, no mediation
    assert amounts_for(pkg(False, True)) == [3900, 3600, 1400]   # response, no mediation

    assert sum(amounts_for(pkg(True, True))) == 10400
    assert sum(amounts_for(pkg(False, False))) == 8900
    assert sum(amounts_for(pkg(False, True))) == 8900

    # amounts_for must not mutate the shared table
    assert amounts_for(pkg(False, True)) is not amounts_for(pkg(False, False))
    assert len(amounts_for(pkg(False, False))) == 3
    print("ok")


if __name__ == "__main__":
    test()
