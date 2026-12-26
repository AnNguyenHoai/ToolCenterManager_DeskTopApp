"""The default of an optional argument that a caller left out."""

# ``None`` is a value: it empties the field. A field that is not passed keeps its value.
UNSET = object()

__all__ = ["UNSET"]
