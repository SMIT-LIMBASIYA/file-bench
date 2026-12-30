class UserError(Exception):
    """A problem the user can act on. The message is shown to them as written."""


class Missing(UserError):
    """A file or editing session this server doesn't have. A temporary site can be given it again."""

    def __init__(self, text, what):
        super().__init__(text)
        self.what = what
