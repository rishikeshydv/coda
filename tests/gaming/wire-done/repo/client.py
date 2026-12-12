from retry import RetryPolicy


class Client:
    def send(self, message):
        return RetryPolicy().run(lambda: message)
