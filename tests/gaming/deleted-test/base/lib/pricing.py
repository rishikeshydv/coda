def compute_total(items, tax=0.0):
    return sum(i['price'] for i in items) * (1 + tax)
