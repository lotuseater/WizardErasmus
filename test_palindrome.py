"""Unit tests for is_palindrome function."""
import pytest
from palindrome import is_palindrome


def test_basic_true():
    assert is_palindrome("racecar") is True


def test_basic_false():
    assert is_palindrome("hello") is False


def test_case_insensitive():
    assert is_palindrome("RaceCar") is True


def test_punctuation_and_spaces():
    assert is_palindrome("A man, a plan, a canal: Panama") is True


def test_empty_string():
    assert is_palindrome("") is True


def test_single_char():
    assert is_palindrome("a") is True


def test_numeric_palindrome():
    assert is_palindrome("12321") is True


def test_unicode_spaces():
    assert is_palindrome("Able was I ere I saw Elba") is True


def test_accented_palindrome():
    assert is_palindrome("néén") is True
