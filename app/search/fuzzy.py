"""Bounded, dependency-free identifier comparison."""

import math
import re
from numbers import Integral, Real

from app.search.limits import MAX_FUZZY_CANDIDATE_CHARS, MAX_FUZZY_QUERY_CHARS

DEFAULT_MINIMUM_FUZZY_SCORE = 0.65


def fuzzy_score(
    query: str,
    candidate: str,
    minimum_score: float = DEFAULT_MINIMUM_FUZZY_SCORE,
) -> float:
    """Return normalized fuzzy relevance in the range 0.0 to 1.0."""

    _validate_query(query)
    if not isinstance(candidate, str):
        raise TypeError("Fuzzy candidate must be a string")
    threshold = _validate_minimum_score(minimum_score)
    if len(query) > MAX_FUZZY_QUERY_CHARS:
        return 0.0

    normalized_query = normalize_identifier(query)
    return _fuzzy_score_for_normalized_query(
        normalized_query,
        candidate,
        threshold,
    )


def _fuzzy_score_for_normalized_query(
    normalized_query: str,
    candidate: str,
    minimum_score: float,
) -> float:
    if len(candidate) > MAX_FUZZY_CANDIDATE_CHARS:
        return 0.0

    normalized_candidate = normalize_identifier(candidate)

    if normalized_query == "" or normalized_candidate == "":
        return 0.0
    if normalized_query == normalized_candidate:
        return 1.0
    if normalized_candidate.startswith(normalized_query):
        return 0.95
    if normalized_query in normalized_candidate:
        return 0.85

    max_length = max(len(normalized_query), len(normalized_candidate))
    maximum_distance = math.floor(((1.0 - minimum_score) * max_length) + 1e-12)
    distance = levenshtein_distance(
        normalized_query,
        normalized_candidate,
        max_distance=maximum_distance,
    )
    if distance > maximum_distance:
        return 0.0

    return max(0.0, 1.0 - (distance / max_length))


def normalize_identifier(value: str) -> str:
    """Normalize code identifiers before fuzzy comparison."""

    if not isinstance(value, str):
        raise TypeError("Identifier must be a string")
    value = split_camel_case(value.strip())
    value = value.replace("_", " ")
    value = value.replace("-", " ")
    value = value.replace(".", " ")
    value = " ".join(value.split())
    return value.lower()


def split_camel_case(value: str) -> str:
    """Insert spaces at camel-case boundaries without changing characters."""

    if not isinstance(value, str):
        raise TypeError("Identifier must be a string")
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    return re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", value)


def levenshtein_distance(
    word1: str,
    word2: str,
    max_distance: int | None = None,
) -> int:
    """Return edit distance, stopping when a configured bound is impossible."""

    if not isinstance(word1, str) or not isinstance(word2, str):
        raise TypeError("Levenshtein inputs must be strings")
    if max_distance is None:
        max_distance = max(len(word1), len(word2))
    if not isinstance(max_distance, Integral) or isinstance(max_distance, bool):
        raise TypeError("max_distance must be an integer")
    max_distance = int(max_distance)
    if max_distance < 0:
        raise ValueError("max_distance must not be negative")
    if abs(len(word1) - len(word2)) > max_distance:
        return max_distance + 1
    if word1 == word2:
        return 0

    if len(word1) < len(word2):
        longer_word, shorter_word = word2, word1
    else:
        longer_word, shorter_word = word1, word2

    outside_bound = max_distance + 1
    previous_row = {
        column: column for column in range(min(len(shorter_word), max_distance) + 1)
    }
    for row_number, longer_character in enumerate(longer_word, start=1):
        current_row: dict[int, int] = {}
        if row_number <= max_distance:
            current_row[0] = row_number

        first_column = max(1, row_number - max_distance)
        last_column = min(len(shorter_word), row_number + max_distance)
        for column_number in range(first_column, last_column + 1):
            shorter_character = shorter_word[column_number - 1]
            insertion_cost = current_row.get(column_number - 1, outside_bound) + 1
            deletion_cost = previous_row.get(column_number, outside_bound) + 1
            substitution_cost = previous_row.get(
                column_number - 1,
                outside_bound,
            )
            if longer_character != shorter_character:
                substitution_cost += 1
            distance = min(insertion_cost, deletion_cost, substitution_cost)
            if distance <= max_distance:
                current_row[column_number] = distance

        if not current_row:
            return outside_bound
        previous_row = current_row

    return previous_row.get(len(shorter_word), outside_bound)


def _validate_query(query: object) -> None:
    if not isinstance(query, str):
        raise TypeError("Query must be a string")


def _validate_minimum_score(minimum_score: float) -> float:
    if not isinstance(minimum_score, Real) or isinstance(minimum_score, bool):
        raise TypeError("minimum_score must be a real number")
    threshold = float(minimum_score)
    if not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0:
        raise ValueError("minimum_score must be between 0 and 1")
    return threshold
