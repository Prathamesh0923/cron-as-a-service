"""Parse expected-status specs like ``"2xx"``, ``"200,201,3xx"`` or ``"200-299"``."""


class StatusSpecError(ValueError):
    pass


def parse_spec(spec: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for raw in (spec or "").split(","):
        token = raw.strip().lower()
        if not token:
            continue
        if len(token) == 3 and token.endswith("xx") and token[0] in "12345":
            base = int(token[0]) * 100
            ranges.append((base, base + 99))
        elif "-" in token:
            lo, _, hi = token.partition("-")
            if not (lo.strip().isdigit() and hi.strip().isdigit()):
                raise StatusSpecError(f"Invalid status range {token!r}")
            lo_i, hi_i = int(lo), int(hi)
            if not (100 <= lo_i <= hi_i <= 599):
                raise StatusSpecError(f"Invalid status range {token!r}")
            ranges.append((lo_i, hi_i))
        elif token.isdigit() and 100 <= int(token) <= 599:
            ranges.append((int(token), int(token)))
        else:
            raise StatusSpecError(f"Invalid status code {token!r}")
    if not ranges:
        raise StatusSpecError("At least one expected status code is required.")
    return ranges


def matches(spec: str, status_code: int) -> bool:
    return any(lo <= status_code <= hi for lo, hi in parse_spec(spec))
