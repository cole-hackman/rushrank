"""
Unified exception handling and error responses for RushRank API.

This module provides:
- Custom exception classes with consistent error codes
- Unified error response format: {"error": str, "code": str, "details": dict | None}
- Exception handlers for FastAPI
"""

from fastapi import Request
from fastapi.responses import JSONResponse
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


class AppException(Exception):
    """Base exception for application errors with unified format."""
    
    def __init__(
        self, 
        message: str, 
        code: str = "INTERNAL_ERROR",
        status_code: int = 500,
        details: Optional[Dict[str, Any]] = None
    ):
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
        super().__init__(message)
    
    def to_response(self) -> Dict[str, Any]:
        """Convert to unified error response format."""
        response = {
            "error": self.message,
            "code": self.code,
        }
        if self.details:
            response["details"] = self.details
        return response


async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    """Handle AppException and return unified error response."""
    logger.warning(f"AppException: {exc.code} - {exc.message}", extra={"details": exc.details})
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_response()
    )


def register_exception_handlers(app):
    """Register all exception handlers on the FastAPI app."""
    app.add_exception_handler(AppException, app_exception_handler)
