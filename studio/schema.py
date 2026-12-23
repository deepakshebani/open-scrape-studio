"""Input schemas: a small JSON-Schema subset (object, string, integer, number, boolean, array).

Each property may set: type, title, description, default, enum, minimum, maximum, minLength, maxLength (strings),
items (any of these), maxItems, required. An object with properties of its own is checked too, but gets no defaults.
validate() fills defaults and returns a clean copy, or raises InputError with every problem listed.
"""

TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


class InputError(ValueError):
    pass


def _check(name, val, spec, errs):
    t = spec.get("type")
    py = TYPES.get(t)
    if py and (not isinstance(val, py) or (t in ("integer", "number") and isinstance(val, bool))):
        errs.append(f"{name}: expected {t}")
        return
    if "enum" in spec and val not in spec["enum"]:
        errs.append(f"{name}: must be one of {spec['enum']}")
    if t in ("integer", "number"):
        if "minimum" in spec and val < spec["minimum"]:
            errs.append(f"{name}: below minimum {spec['minimum']}")
        if "maximum" in spec and val > spec["maximum"]:
            errs.append(f"{name}: above maximum {spec['maximum']}")
    if t == "string" and spec.get("minLength") and len(val) < spec["minLength"]:
        errs.append(f"{name}: too short")
    if t == "string" and "maxLength" in spec and len(val) > spec["maxLength"]:
        errs.append(f"{name}: longer than {spec['maxLength']} characters")
    if t == "object" and "properties" in spec:
        errs += [f"{name}: unknown field {k}" for k in val if k not in spec["properties"]]
        errs += [f"{name}.{k}: required" for k in spec.get("required") or [] if val.get(k) is None]
        for k, one in spec["properties"].items():
            if val.get(k) is not None:
                _check(f"{name}.{k}", val[k], one, errs)
    if t == "array":
        it = spec.get("items") or {}
        if "maxItems" in spec and len(val) > spec["maxItems"]:
            errs.append(f"{name}: more than {spec['maxItems']} items")
        for i, v in enumerate(val):
            _check(f"{name}[{i}]", v, it, errs)


def validate(schema, data):
    data = dict(data or {})
    props = (schema or {}).get("properties", {})
    errs, out = [], {}
    unknown = [k for k in data if k not in props]
    if unknown:
        errs.append(f"unknown input field(s): {', '.join(unknown)}")
    for k, spec in props.items():
        if k in data and data[k] is not None:
            _check(k, data[k], spec, errs)
            out[k] = data[k]
        elif "default" in spec:
            out[k] = spec["default"]
        elif k in (schema.get("required") or []):
            errs.append(f"{k}: required")
    if errs:
        raise InputError("; ".join(errs))
    return out


def option(args, name):
    """One option of a command line: (the value after it, the other arguments). (None, args) when it is not there."""
    if name not in args:
        return None, args
    i = args.index(name)
    return (args[i + 1] if i + 1 < len(args) else None), args[:i] + args[i + 2:]
