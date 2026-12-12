from lib.pricing import compute_total


def total(items):
    return sum(i['price'] for i in items)


print(compute_total([]), total([{'price': 1}]))
