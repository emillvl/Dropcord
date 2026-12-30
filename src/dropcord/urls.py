import re
from urllib.parse import urljoin, urlsplit

from .errors import DropError, Exit

_MARKDOWN = re.compile(r"\[(?:\\[\x20-\x7e]|[^\[\]\\\r\n])*\]\((.*)\)\Z")
_ESCAPE = re.compile(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\]\\^_`{|}~])")


def input_url(value: str) -> str:
    if value.startswith("["):
        wrapper = _MARKDOWN.fullmatch(value)
        if not wrapper:
            raise DropError(Exit.USAGE, "Expected one complete Markdown link.")
        destination = wrapper[1]
        if destination.startswith("<") and destination.endswith(">"):
            destination = destination[1:-1]
        else:
            depth = 0
            unescaped = _ESCAPE.sub("", destination)
            for character in unescaped:
                if character == "(":
                    depth += 1
                elif character == ")":
                    depth -= 1
                    if depth < 0:
                        raise DropError(Exit.USAGE, "Unbalanced parentheses in the Markdown link.")
            if depth:
                raise DropError(Exit.USAGE, "Unbalanced parentheses in the Markdown link.")
        value = _ESCAPE.sub(r"\1", destination)
    return validate_url(value)


def validate_url(value: str) -> str:
    if (
        not value
        or len(value) > 32760
        or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '\\<>"' for c in value)
    ):
        raise DropError(Exit.USAGE, "Expected an absolute HTTP or HTTPS URL without whitespace.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or "%" in parsed.netloc
            or port == 0
        ):
            raise ValueError
        parsed.hostname.encode("idna")
    except ValueError as error:
        raise DropError(
            Exit.USAGE, "Expected an absolute HTTP or HTTPS URL without credentials."
        ) from error
    return value


def resource_url(base: str, value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 32760:
        return None
    try:
        # Keep absolute resource references intact, including signed queries.
        return validate_url(value if urlsplit(value).scheme else urljoin(base, value))
    except (DropError, ValueError):
        return None


def origin(value: str) -> tuple[str, str, int]:
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    return (
        parsed.scheme,
        host.encode("idna").decode("ascii").rstrip("."),
        (parsed.port or (443 if parsed.scheme == "https" else 80)),
    )
