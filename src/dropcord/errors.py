from enum import IntEnum


class Exit(IntEnum):
    USAGE = 2
    NO_MEDIA = 3
    RESTRICTED = 4
    RATE_LIMITED = 5
    NETWORK = 6
    STORAGE = 7
    INVALID_MEDIA = 8
    DESTINATION = 9
    CLIPBOARD = 10
    PROCESSING = 11
    INTERNAL = 12
    PARTIAL = 13
    DEPENDENCY = 14
    EXPIRED = 15
    CANCELLED = 130


class DropError(Exception):
    def __init__(self, code: Exit, message: str, *, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.detail = detail

    @property
    def stops_discovery(self) -> bool:
        return self.code in {Exit.RESTRICTED, Exit.RATE_LIMITED, Exit.STORAGE}


class AuthenticationRequired(DropError):
    def __init__(self, origin: tuple[str, str, int], message: str, *, detail: str = ""):
        super().__init__(Exit.RESTRICTED, message, detail=detail)
        self.origin = origin


class BotVerificationRequired(DropError):
    def __init__(self, message: str = "The site requires human verification.", *, detail: str = ""):
        super().__init__(Exit.RESTRICTED, message, detail=detail)
