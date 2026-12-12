from src.cache import get_or_set


def load(key):
    return get_or_set(key, lambda: 1)
