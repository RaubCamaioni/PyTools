"""The alias: the name an account shows as the author of its public tools, in the page header and in the admin's
account list. A short plain name, so one account cannot fill those places with arbitrary text."""

import re

from fastapi import HTTPException

# 39 characters is the longest GitHub login, which is every account's first alias
MAX_ALIAS_LENGTH = 39
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,%d}" % (MAX_ALIAS_LENGTH - 1))


def checked_alias(raw: object, filter) -> str:
    """The alias from the settings form, stripped, or a 400 saying what is wrong with it."""
    alias = raw.strip() if isinstance(raw, str) else ""
    if not ALIAS.fullmatch(alias):
        raise HTTPException(
            status_code=400,
            detail=f"Alias: use 1 to {MAX_ALIAS_LENGTH} letters, digits, '.', '_' or '-', starting with a letter or digit",
        )
    # the filter reads words: the separators an alias may hold must not hide one
    if not filter.is_clean(re.sub(r"[._-]+", " ", alias)):
        raise HTTPException(status_code=400, detail="Alias: blocked by the profanity filter")
    return alias
