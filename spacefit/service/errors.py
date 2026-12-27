class Missing(Exception):
    pass


class Forbidden(Exception):
    pass


class Unavailable(Exception):
    pass


class BadInput(Exception):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field


class Conflict(Exception):
    def __init__(self, current: str | None):
        super().__init__(
            "Данные изменились или запрос уже выполнен с другими параметрами. Обновите сведения."
        )
        self.current = current


class Unauthenticated(Exception):
    pass


class TooMany(Exception):
    pass
