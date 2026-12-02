class DocumentRejected(Exception):
    """A file that must not be processed. `code` is stable and safe to show/log."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


TOO_LARGE = "FILE_TOO_LARGE"
EMPTY = "EMPTY_FILE"
UNSUPPORTED = "UNSUPPORTED_FORMAT"
EXTENSION_MISMATCH = "EXTENSION_MISMATCH"
ENCRYPTED = "ENCRYPTED_OR_PASSWORD_PROTECTED"
LEGACY_OR_ENCRYPTED_OFFICE = "LEGACY_OR_ENCRYPTED_OFFICE_FILE"
MACROS = "MACROS_NOT_ALLOWED"
ARCHIVE_UNSAFE = "ARCHIVE_UNSAFE"
MALFORMED = "MALFORMED_FILE"
TOO_COMPLEX = "DOCUMENT_TOO_COMPLEX"
NO_TEXT = "NO_EXTRACTABLE_TEXT"
