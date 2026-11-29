from fastapi import HTTPException, status

class AlgoSphereException(HTTPException):
    def __init__(self, status_code: int, detail: str):
        super().__init__(status_code=status_code, detail=detail)

class EntityNotFoundException(AlgoSphereException):
    def __init__(self, entity: str, entity_id: str):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{entity} with ID '{entity_id}' not found."
        )

class InsufficientFundsException(AlgoSphereException):
    def __init__(self, required: float, available: float):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient virtual funds. Required: ₹{required:.2f}, Available: ₹{available:.2f}"
        )

class InvalidOrderException(AlgoSphereException):
    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid simulated order: {detail}"
        )

class UnauthorizedException(AlgoSphereException):
    def __init__(self, detail: str = "Invalid or expired authentication credentials"):
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail
        )
