class DomainError(Exception):
    def __init__(self, status: int, error_code: str, message: str):
        super().__init__(message)
        self.status = status
        self.error_code = error_code
        self.message = message


def not_found(what: str = "Resource") -> DomainError:
    return DomainError(404, "NOT_FOUND", f"{what} not found")
