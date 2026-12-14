def phone_from_message(message) -> str | None:
    """Extract a manually entered number or the sender's own shared contact."""
    contact = getattr(message, "contact", None)
    if contact is not None:
        sender = getattr(message, "from_user", None)
        if sender is None or contact.user_id != sender.id:
            return None
        phone = contact.phone_number.strip()
        return phone or None

    text = (getattr(message, "text", None) or "").strip()
    return text or None
