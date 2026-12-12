def parse_header(line):
    key, _, value = line.partition(':')
    return key.strip(), value.strip()


def parse(text):
    first = text.splitlines()[0]
    return parse_header(first)
