"""Safe generation errors shared by provider implementations."""

class LLMError(RuntimeError):
    """Base class for user-facing LLM failures.

    ``message`` is a one-line, safe-to-print explanation; ``hint`` is an
    optional actionable suggestion (e.g. "start LM Studio").
    """

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class LLMConnectionError(LLMError):
    """Could not reach the generation server."""


class LLMTimeoutError(LLMError):
    """The connection or response exceeded the configured timeout."""

    def __init__(self, message: str, *, phase: str = "response", hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.phase = phase


class LLMStreamInterruptedError(LLMError):
    """The server disconnected before completing the suggestion."""


class LLMResponseError(LLMError):
    """The server returned a response that does not match the API."""


class LLMOutputFormatError(LLMError):
    """The generated answer could not be published in a usable format."""


class LLMModelUnavailableError(LLMError):
    """The provider identified the selected model as unavailable."""


class LLMServerError(LLMError):
    """The provider sent an error inside a response stream."""


class LLMHttpError(LLMError):
    """The server answered with an HTTP error status code."""

    def __init__(self, message: str, *, status_code: int, hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.status_code = status_code
