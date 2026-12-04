"""The scan's undo record keeps the fixtures a scan slid out of its pillars (backlog #74)."""

from app.services.room_scan.undo import (
    PILLAR_SLIDES, record_moves, recorded_slides, slides_put_back_words, undo_count,
)


def slide(fixture_id: int, came_from: float, went_to: float) -> dict:
    return {
        "rig_fixture_id": fixture_id, "name": f"Spot {fixture_id}",
        "from": {"x": came_from, "y": 1.0, "z": 1.5, "rotation_y": None},
        "to": {"x": went_to, "y": 1.0, "z": 1.5, "rotation_y": None},
        "clear_of": "Pillar 1",
    }


MOVE = {"rig_fixture_id": 9, "name": "Wash 9", "from": (0.0, 3.0, 0.0), "to": (1.0, 3.0, 0.0), "tags_before": []}


def test_an_apply_that_only_slid_still_makes_a_record_that_counts_them():
    record = record_moves(None, [], "club.obj", [slide(1, 2.0, 2.4)])
    assert record is not None and record["moves"] == []
    assert recorded_slides(record) == [slide(1, 2.0, 2.4)]
    assert undo_count(record) == 1


def test_an_apply_with_neither_leaves_the_record_as_it_was():
    earlier = record_moves(None, [], "a.obj", [slide(1, 2.0, 2.4)])
    assert record_moves(earlier, [], "b.obj", []) is earlier
    assert record_moves(None, [], "b.obj", None) is None


def test_a_record_without_slides_has_no_such_key_as_before():
    record = record_moves(None, [MOVE], "club.obj")
    assert PILLAR_SLIDES not in record and undo_count(record) == 1
    assert recorded_slides(record) == [] and recorded_slides(None) == []


def test_a_second_scan_keeps_the_first_from_and_the_last_to_and_the_first_scans_other_slides():
    first = record_moves(None, [MOVE], "a.obj", [slide(1, 2.0, 2.4), slide(2, 5.0, 5.3)])
    second = record_moves(first, [], "b.obj", [slide(1, 2.4, 2.9)])
    by_id = {entry["rig_fixture_id"]: entry for entry in recorded_slides(second)}
    assert by_id[1]["from"]["x"] == 2.0 and by_id[1]["to"]["x"] == 2.9
    assert by_id[2] == slide(2, 5.0, 5.3)
    assert [entry["rig_fixture_id"] for entry in second["moves"]] == [9]
    assert undo_count(second) == 3
    # The earlier record is never changed in place.
    assert recorded_slides(first)[0]["to"]["x"] == 2.4


def test_a_fixture_moved_between_the_two_scans_goes_back_only_to_where_it_was_put():
    first = record_moves(None, [], "a.obj", [slide(1, 2.0, 2.4)])
    # A person dragged it to 3.0 before the second scan slid it on to 3.3.
    second = record_moves(first, [], "b.obj", [slide(1, 3.0, 3.3)])
    assert recorded_slides(second) == [slide(1, 3.0, 3.3)]


def test_the_words():
    assert slides_put_back_words(1, 0) == "1 fixture the scan slid out of a pillar put back where it stood before it."
    assert slides_put_back_words(2, 1) == (
        "2 fixtures the scan slid out of a pillar put back where they stood before it. "
        "1 fixture the scan slid out of a pillar left alone, because it has been moved since."
    )
