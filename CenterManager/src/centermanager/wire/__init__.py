"""Portable typed JSON codec for CenterManager client/server processes."""
from __future__ import annotations

import importlib
import math
import sys
from collections.abc import Mapping, Set
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import attributes, make_transient_to_detached

from centermanager.database.base import Base, is_credential


class WireEncodeError(ValueError):
    """A value cannot be represented by the wire format."""


class WireDecodeError(ValueError):
    """A payload is malformed or requests a disallowed type."""


class WireTypeNotAllowed(WireDecodeError):
    """A requested type is outside the wire codec allowlist."""


class RemoteServiceError(Exception):
    """Safe fallback for a remote exception unavailable to this process."""

    def __init__(self, remote_type: str, message: str):
        self.remote_type = remote_type
        super().__init__(message)

    def __str__(self) -> str:
        return f"{self.remote_type}: {super().__str__()}"


_ALLOWED = (
    "centermanager.services.", "centermanager.dto.", "centermanager.events.",
    "centermanager.models.", "centermanager.core.", "centermanager.security.",
    "centermanager.database.",
)


# Services raise these directly for invalid input; callers catch them by class.
_BUILTIN_EXCEPTIONS = {"builtins.ValueError": ValueError, "builtins.TypeError": TypeError}


def _type_name(cls: type) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def _resolve_type(name: Any, *, allow_import: bool = False) -> type:
    if not isinstance(name, str) or "." not in name:
        raise WireDecodeError("Invalid wire type name.")
    module_name, _, class_name = name.rpartition(".")
    if not class_name or "." in class_name or "<locals>" in name:
        raise WireDecodeError(f"Invalid wire type name: {name!r}.")
    if not any(module_name.startswith(prefix) for prefix in _ALLOWED):
        raise WireTypeNotAllowed(f"Wire type is not allowlisted: {name}.")
    module = sys.modules.get(module_name)
    if module is None:
        if not allow_import:
            raise WireDecodeError(f"Wire module is not loaded: {module_name}.")
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            raise WireDecodeError(f"Unable to resolve wire type: {name}.") from exc
    try:
        cls = getattr(module, class_name)
    except AttributeError as exc:
        raise WireDecodeError(f"Unable to resolve wire type: {name}.") from exc
    if not isinstance(cls, type) or cls.__module__ != module_name:
        raise WireDecodeError(f"Wire symbol is not a class: {name}.")
    return cls


def _unmapped_attributes(cls: type) -> tuple[str, ...]:
    """Attributes a model sends although they are not stored; only when set."""
    return getattr(cls, "__wire_attributes__", ())


# A mapped class, or one to-one relationship as (class, name), with the attributes to send.
Limits = Mapping[type | tuple[type, str], Set[str]]


class _Encoder:
    def __init__(self, limited: Limits | None = None):
        self.limited = limited or {}
        self.orm_ids: dict[tuple[int, Set[str] | None], int] = {}
        self.next_id = 1

    def encode(self, value: Any) -> Any:
        # str/int Enum subclasses must be detected before primitive scalars.
        if isinstance(value, Enum):
            return {"$enum": _type_name(type(value)), "v": self.encode(value.value)}
        if value is None or isinstance(value, (bool, int, str)):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise WireEncodeError("Non-finite float is not a JSON number.")
            return value
        if isinstance(value, Decimal):
            if not value.is_finite() or abs(value.adjusted()) > 28:
                raise WireEncodeError("Decimal must be finite and within the supported exponent range.")
            return {"$d": str(value)}
        if isinstance(value, datetime):
            return {"$dt": value.isoformat()}
        if isinstance(value, date):
            return {"$date": value.isoformat()}
        if isinstance(value, time):
            return {"$time": value.isoformat()}
        if isinstance(value, list):
            return [self.encode(item) for item in value]
        if isinstance(value, tuple):
            return {"$tuple": [self.encode(item) for item in value]}
        if isinstance(value, dict):
            if any(type(key) is int for key in value):
                # JSON would turn integer keys (e.g. student ids) into strings.
                if not all(type(key) in (int, str) for key in value):
                    raise WireEncodeError("Wire dictionaries require string or integer keys.")
                return {"$map": [[key, self.encode(item)] for key, item in value.items()]}
            if not all(isinstance(key, str) for key in value):
                raise WireEncodeError("Wire dictionaries require string or integer keys.")
            if any(key.startswith("$") for key in value):
                raise WireEncodeError("Wire dictionaries cannot use reserved '$' keys.")
            return {key: self.encode(item) for key, item in value.items()}

        state = sa_inspect(value, raiseerr=False)
        if state is not None and getattr(state, "mapper", None) is not None:
            return self._orm(value, state)
        if is_dataclass(value) and not isinstance(value, type):
            return {
                "$dc": _type_name(type(value)),
                "f": {f.name: self.encode(getattr(value, f.name)) for f in fields(value) if f.init},
            }
        raise WireEncodeError(f"Unsupported wire value: {type(value).__qualname__}.")

    def _related(self, owner: type, name: str, value: Any) -> Any:
        allowed = self.limited.get((owner, name))
        if allowed is None or value is None:
            return self.encode(value)
        return self._orm(value, sa_inspect(value), allowed)

    def _orm(self, value: Any, state: Any, allowed: Set[str] | None = None) -> dict[str, Any]:
        if allowed is None:
            allowed = self.limited.get(state.mapper.class_)
        # The same row may appear once in full and once limited.
        identity = (id(value), None if allowed is None else frozenset(allowed))
        if identity in self.orm_ids:
            return {"$ref": self.orm_ids[identity]}
        object_id = self.next_id
        self.next_id += 1
        self.orm_ids[identity] = object_id
        mapper = state.mapper
        if not issubclass(mapper.class_, Base):
            raise WireEncodeError("Only CenterManager Base-mapped models are supported.")
        loaded = state.dict
        if allowed is not None:
            loaded = {key: value for key, value in loaded.items() if key in allowed}
        columns = {
            prop.key: self.encode(loaded[prop.key])
            for prop in mapper.column_attrs
            if prop.key in loaded and prop.key not in state.unloaded and not is_credential(prop)
        }
        for name in _unmapped_attributes(mapper.class_):
            if name in value.__dict__ and (allowed is None or name in allowed):
                columns[name] = self.encode(value.__dict__[name])
        relations = {
            rel.key: self._related(mapper.class_, rel.key, loaded[rel.key])
            for rel in mapper.relationships
            if rel.key in loaded and rel.key not in state.unloaded
        }
        return {"$orm": _type_name(mapper.class_), "$id": object_id, "f": columns, "r": relations}


class _Decoder:
    def __init__(self, *, allow_import: bool = False):
        self.allow_import = allow_import
        self.orm_objects: dict[int, Any] = {}

    def decode(self, data: Any) -> Any:
        if data is None or isinstance(data, (bool, int, float, str)):
            return data
        if isinstance(data, list):
            return [self.decode(item) for item in data]
        if not isinstance(data, dict):
            raise WireDecodeError(f"Unsupported JSON value: {type(data).__name__}.")
        if "$ref" in data:
            if set(data) != {"$ref"}:
                raise WireDecodeError("Malformed ORM reference.")
            try:
                return self.orm_objects[data["$ref"]]
            except (KeyError, TypeError) as exc:
                raise WireDecodeError("Unknown or forward ORM reference.") from exc
        if "$d" in data and set(data) == {"$d"}:
            try:
                raw = data["$d"]
                if not isinstance(raw, str) or len(raw) > 64:
                    raise WireDecodeError("Invalid or oversized Decimal payload.")
                value = Decimal(raw)
                if not value.is_finite() or abs(value.adjusted()) > 28:
                    raise WireDecodeError("Decimal must be finite and within the supported exponent range.")
                return value
            except (InvalidOperation, TypeError, ValueError) as exc:
                if isinstance(exc, WireDecodeError):
                    raise
                raise WireDecodeError("Invalid Decimal payload.") from exc
        for marker, parser in (
            ("$date", date.fromisoformat),
            ("$dt", datetime.fromisoformat),
            ("$time", time.fromisoformat),
        ):
            if marker in data and set(data) == {marker}:
                try:
                    return parser(data[marker])
                except (TypeError, ValueError) as exc:
                    raise WireDecodeError(f"Invalid {marker} payload.") from exc
        if "$tuple" in data and set(data) == {"$tuple"}:
            if not isinstance(data["$tuple"], list):
                raise WireDecodeError("Invalid tuple payload.")
            return tuple(self.decode(item) for item in data["$tuple"])
        if "$map" in data and set(data) == {"$map"}:
            pairs = data["$map"]
            if not isinstance(pairs, list) or not all(
                isinstance(pair, list) and len(pair) == 2 and type(pair[0]) in (int, str)
                for pair in pairs
            ):
                raise WireDecodeError("Invalid map payload.")
            result = {key: self.decode(item) for key, item in pairs}
            if len(result) != len(pairs):
                raise WireDecodeError("Duplicate map key.")
            return result
        if "$enum" in data:
            if set(data) != {"$enum", "v"}:
                raise WireDecodeError("Malformed enum payload.")
            cls = _resolve_type(data["$enum"], allow_import=self.allow_import)
            if not issubclass(cls, Enum):
                raise WireDecodeError("$enum must resolve to an Enum.")
            try:
                return cls(self.decode(data["v"]))
            except (TypeError, ValueError) as exc:
                raise WireDecodeError("Invalid enum value.") from exc
        if "$dc" in data:
            if set(data) != {"$dc", "f"} or not isinstance(data["f"], dict):
                raise WireDecodeError("Malformed dataclass payload.")
            cls = _resolve_type(data["$dc"], allow_import=self.allow_import)
            if not is_dataclass(cls):
                raise WireDecodeError("$dc must resolve to a dataclass.")
            allowed = {f.name for f in fields(cls) if f.init}
            if not set(data["f"]).issubset(allowed):
                raise WireDecodeError("Unknown dataclass field.")
            try:
                return cls(**{key: self.decode(val) for key, val in data["f"].items()})
            except Exception as exc:
                raise WireDecodeError("Unable to construct dataclass.") from exc
        if "$orm" in data:
            return self._orm(data)
        if any(isinstance(key, str) and key.startswith("$") for key in data):
            raise WireDecodeError("Unknown or malformed reserved wire marker.")
        return {key: self.decode(val) for key, val in data.items()}

    def _orm(self, data: dict[str, Any]) -> Any:
        if set(data) != {"$orm", "$id", "f", "r"}:
            raise WireDecodeError("Malformed ORM payload.")
        object_id, columns, relations = data["$id"], data["f"], data["r"]
        if not isinstance(object_id, int) or isinstance(object_id, bool) or object_id <= 0:
            raise WireDecodeError("Invalid ORM identity.")
        if object_id in self.orm_objects or not isinstance(columns, dict) or not isinstance(relations, dict):
            raise WireDecodeError("Duplicate identity or invalid ORM fields.")
        cls = _resolve_type(data["$orm"], allow_import=self.allow_import)
        if not issubclass(cls, Base):
            raise WireDecodeError("$orm must resolve to a mapped Base class.")
        try:
            mapper = sa_inspect(cls)
            obj = mapper.class_manager.new_instance()
            self.orm_objects[object_id] = obj
            unmapped = _unmapped_attributes(cls)
            if not set(columns).issubset({p.key for p in mapper.column_attrs}.union(unmapped)):
                raise WireDecodeError("Unknown ORM column.")
            if not set(relations).issubset({p.key for p in mapper.relationships}):
                raise WireDecodeError("Unknown ORM relationship.")
            for key, value in columns.items():
                if key in unmapped:
                    setattr(obj, key, self.decode(value))
                else:
                    attributes.set_committed_value(obj, key, self.decode(value))
            for key, value in relations.items():
                attributes.set_committed_value(obj, key, self.decode(value))
            make_transient_to_detached(obj)
            return obj
        except Exception as exc:
            self.orm_objects.pop(object_id, None)
            if isinstance(exc, WireDecodeError):
                raise
            raise WireDecodeError(f"Unable to create detached ORM object {data['$orm']}.") from exc


def encode(value: Any, *, limited: Limits | None = None) -> Any:
    """Encode supported values as JSON-compatible primitives and tagged objects.

    ``limited`` names, for a mapped class or for the row a to-one relationship
    names, the only attributes to send at any depth. The others reach the client as
    not loaded, never as empty.
    """
    return _Encoder(limited).encode(value)


def decode(data: Any, *, allow_import: bool = False) -> Any:
    """Decode a payload; importing allowlisted types is opt-in for trusted clients."""
    return _Decoder(allow_import=allow_import).decode(data)


def encode_exception(exc: BaseException) -> dict[str, Any]:
    """Encode remote exception type/message and args when representable."""
    if not isinstance(exc, BaseException):
        raise TypeError("encode_exception expects an exception")
    result = {"type": _type_name(type(exc)), "message": str(exc)}
    try:
        result["args"] = encode(tuple(exc.args))
    except WireEncodeError:
        pass
    return result


def decode_exception(data: Any, *, allow_import: bool = False) -> Exception:
    """Recreate an allowlisted Exception; importing types is opt-in."""
    if not isinstance(data, dict) or not isinstance(data.get("type"), str):
        raise WireDecodeError("Malformed remote exception.")
    name, message = data["type"], data.get("message", "")
    if not isinstance(message, str):
        raise WireDecodeError("Remote exception message must be a string.")
    if "." not in name or not name.rpartition(".")[2] or "<locals>" in name:
        raise WireDecodeError("Invalid remote exception type name.")
    try:
        cls = _BUILTIN_EXCEPTIONS.get(name) or _resolve_type(name, allow_import=allow_import)
    except WireTypeNotAllowed:
        return RemoteServiceError(name, message)
    except WireDecodeError:
        if allow_import:
            return RemoteServiceError(name, message)
        raise
    if not issubclass(cls, Exception):
        raise WireDecodeError("Remote exception type is not an Exception.")
    try:
        args = decode(data["args"], allow_import=allow_import) if "args" in data else (message,)
        if not isinstance(args, tuple):
            raise WireDecodeError("Remote exception args must be a tuple.")
        obj = cls.__new__(cls)
        Exception.__init__(obj, *args)
        return obj
    except WireDecodeError:
        raise
    except Exception:
        return RemoteServiceError(name, message)


__all__ = [
    "encode", "decode", "encode_exception", "decode_exception",
    "WireEncodeError", "WireDecodeError", "WireTypeNotAllowed", "RemoteServiceError",
]
