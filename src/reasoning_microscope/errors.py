"""
Exception classes for the failures of fetching literature (a base class and the retryable failures).
"""


class LiteratureFetchError(Exception):
  """Base class of the errors in this file."""

  def __init__(self, message: str | None = None, additional_info=None):
    self.message = message or self.__doc__
    self.additional_info = additional_info
    super().__init__(self.message)

  def __str__(self) -> str:
    if self.additional_info:
      return f"{self.message} Additional info: {self.additional_info}"
    return self.message


class RetryableError(LiteratureFetchError):
  """Base class for retryable errors."""

  def __init__(self, message: str | None = None, additional_info=None, max_retries: int = 3):
    self.max_retries = max_retries
    super().__init__(message, additional_info)


class PaperFetchError(RetryableError):
  """Transient failure of the paper API / PDF fetch (timeout, 5xx, etc.). Retryable."""
  pass
