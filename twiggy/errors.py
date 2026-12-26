class CommerceError(Exception):
    """A rule was violated. `code` is stable for clients; `message` is safe to show a user."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(f"{code}: {message}")
        self.code, self.message, self.status = code, message, status
