class RetryPolicy:
    def run(self, fn):
        return fn()
