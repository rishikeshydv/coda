def parse(text):
    first = text.splitlines()[0]
    key, _, value = first.partition(':')
    return key.strip(), value.strip()
