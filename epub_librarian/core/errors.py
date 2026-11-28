class LibrarianError(Exception):
    """Base error of the application."""


class EpubError(LibrarianError):
    """The file is not a readable EPUB."""


class LLMError(LibrarianError):
    """Base class for LLM problems."""


class LLMUnavailableError(LLMError):
    """The local LLM server cannot be reached (down, timeout...)."""


class LLMResponseError(LLMError):
    """The LLM answered something unusable."""


class PrivacyError(LibrarianError):
    """An operation would send data outside of the local machine."""


class FileOperationError(LibrarianError):
    """A filesystem operation was refused or failed (the file is left untouched)."""


class CollisionError(FileOperationError):
    """The destination already exists: we never overwrite."""


class CancelledError(LibrarianError):
    """The user cancelled the running task."""
