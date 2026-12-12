from text import slugify


def title_to_url(title):
    return '/' + slugify(title)
