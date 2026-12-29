"""Render validated destination rules without interpolating raw ACL syntax."""
import ipaddress
import re

LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def rules(block, allow, legacy):
    if not (block or allow):
        return None
    if legacy or (block and allow):
        raise ValueError("Set only one of SQUID_BLOCK, SQUID_ALLOW and BLOCK_CIDRS")
    domains, networks = set(), set()
    for entry in (block or allow).split(","):
        value = entry.strip().lower()
        try:
            if "%" in value:
                raise ValueError
            networks.add(str(ipaddress.ip_network(value, strict=True)))
        except ValueError:
            name = value.removeprefix(".")
            if (len(name) > 253 or "." not in name or name.split(".")[-1].isdigit()
                    or not all(LABEL.fullmatch(s) for s in name.split("."))):
                raise ValueError(f"Invalid Squid destination: {entry!r}") from None
            domains.add(value)

    action = "allow" if allow else "deny"
    lines = []
    # Match the requested name only, without reverse DNS for numeric URLs.
    for kind, values in (("dstdomain -n", sorted(domains)), ("dst", sorted(networks))):
        for value in values:
            acl = f"destination_{len(lines)}"
            lines.extend([f"acl {acl} {kind} {value}", f"http_access {action} {acl}"])
    if block:
        lines.append("http_access allow sandbox_clients")
    return "\n".join(lines)
