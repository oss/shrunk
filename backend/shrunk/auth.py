"""Authentication helpers shared by FastAPI dependencies."""


def bearer_token(header: str) -> str | None:
    parts = header.split()
    return parts[1] if header.startswith("Bearer ") and len(parts) == 2 else None
