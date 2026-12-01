"""Remove login parameters from public URLs without re-encoding business parameters."""

import re
from urllib.parse import unquote


PRIVATE_KEYS = frozenset({
    "accesstoken", "accounttoken", "accountaccesstoken", "accountrefreshtoken", "accountsessiontoken",
    "accountmid", "authtoken", "authorization", "authkey", "authticket",
    "bh3token", "bbstoken", "combtoken", "combotoken", "cookie", "cookietoken",
    "devicefp", "gamebiztoken", "gametoken", "idtoken", "loginticket", "logintoken",
    "ltoken", "ltmid", "ltuid", "midtoken", "refreshtoken", "session", "sessionid", "sessionkey",
    "sessiontoken", "sessionticket", "stoken", "stuid", "stmid", "ticket", "token", "usertoken",
    "xrpctoken", "ssotoken", "ssoticket", "oauthtoken", "jwt", "jwttoken", "clientsecret",
    "password", "passwd", "apikey",
})


def private_key(name):
    if not isinstance(name, str):
        return False
    key = unquote(name).casefold().replace("_", "").replace("-", "")
    return key in PRIVATE_KEYS or re.sub(r"v\d+$", "", key) in PRIVATE_KEYS


# Keep the spelling, order and encoding of every surviving parameter.
QUERY = re.compile(r"""([?#]|&amp;|&|\\u0026)([^?#\s"'<>\\，。；！？、）】]+(?:\\u0026[^?#\s"'<>\\，。；！？、）】]+)*)""", re.I)
SEPARATOR = re.compile(r"(&amp;|&|\\u0026)", re.I)
ENCODED_QUERY = re.compile(r"""(%3f|%23)((?:(?!%23|%3f)[^?#&\s"'<>\\，。；！？、）】])+)""", re.I)
ENCODED_SEPARATOR = re.compile(r"(%26(?:amp%3b)?)", re.I)


def clean_query(match, separator, equals):
    prefix, query = match.groups()
    fields = separator.split(query)
    kept = []
    changed = False
    for i in range(0, len(fields), 2):
        field = fields[i]
        split = re.split(equals, field, maxsplit=1, flags=re.I)
        if len(split) == 2 and private_key(split[0]):
            changed = True
            continue
        if kept:
            kept.append(fields[i - 1])
        kept.append(field)
    if not changed:
        return match.group()
    return prefix + "".join(kept) if any(kept) else ""


def strip_private_parameters(value):
    if not isinstance(value, str) or not any(marker in value for marker in ("?", "#", "&", "%", "\\u0026")):
        return value
    if "%" in value:
        value = ENCODED_QUERY.sub(lambda m: clean_query(m, ENCODED_SEPARATOR, r"%3d"), value)
    return QUERY.sub(lambda m: clean_query(m, SEPARATOR, "="), value)


def public_data(value):
    if isinstance(value, dict):
        return {strip_private_parameters(k): public_data(v) for k, v in value.items() if not private_key(k)}
    if isinstance(value, list):
        return [public_data(item) for item in value]
    return strip_private_parameters(value)
