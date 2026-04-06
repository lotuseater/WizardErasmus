"""Palindrome checker — Unicode-aware, ignores case and non-alphanumeric characters."""


def is_palindrome(s: str) -> bool:
    """Check whether *s* is a palindrome.

    The comparison is case-insensitive and keeps only alphanumeric
    characters (including Unicode letters/digits).

    >>> is_palindrome("racecar")
    True
    >>> is_palindrome("hello")
    False
    >>> is_palindrome("")
    True
    """
    cleaned = "".join(ch for ch in s.lower() if ch.isalnum())
    return cleaned == cleaned[::-1]


if __name__ == "__main__":
    examples = [
        "racecar",
        "hello",
        "A man, a plan, a canal: Panama",
        "RaceCar",
        "",
        "12321",
        "Able was I ere I saw Elba",
    ]
    for text in examples:
        print(f"is_palindrome({text!r:>40}) -> {is_palindrome(text)}")
