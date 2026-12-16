from email_validator import EmailNotValidError, validate_email


def normalize_email(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        address = validate_email(value.strip(), check_deliverability=False)
    except EmailNotValidError:
        return None
    return address.normalized.casefold()
