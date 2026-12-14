class ContactInvalid(Exception):
    """The contact message breaks a rule the form should have caught (the view answers 422)."""
