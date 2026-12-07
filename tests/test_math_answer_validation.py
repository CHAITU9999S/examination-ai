from app.services.subjective_grading import (
    _binomial_square_identity,
    _has_complete_binomial_square_expansion,
)


def test_binomial_square_identity_is_detected_from_question():
    assert _binomial_square_identity(
        "Expand (a+b)^2",
        "a^2 + 2ab + b^2",
    ) == ("a", "+", "b")


def test_complete_binomial_square_expansion_passes():
    identity = ("a", "+", "b")
    assert _has_complete_binomial_square_expansion(
        "a^2 + 2ab + b^2",
        identity,
    ) is True
    assert _has_complete_binomial_square_expansion(
        "b² + 2ba + a²",
        identity,
    ) is True


def test_missing_or_wrong_cross_term_fails():
    identity = ("a", "+", "b")
    assert _has_complete_binomial_square_expansion(
        "a^2 + b^2",
        identity,
    ) is False
    assert _has_complete_binomial_square_expansion(
        "a^2 - 2ab + b^2",
        identity,
    ) is False


def test_factored_equivalent_is_left_for_semantic_evaluation():
    assert _has_complete_binomial_square_expansion(
        "(a+b)^2",
        ("a", "+", "b"),
    ) is None


def test_negative_binomial_requires_negative_cross_term():
    identity = ("a", "-", "b")
    assert _has_complete_binomial_square_expansion(
        "a^2 - 2ab + b^2",
        identity,
    ) is True
    assert _has_complete_binomial_square_expansion(
        "a^2 + 2ab + b^2",
        identity,
    ) is False
