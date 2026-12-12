# get_or_set() caches the value of fn() under key
def get_or_set(key, fn, store={}):
    if key not in store:
        store[key] = fn()
    return store[key]
