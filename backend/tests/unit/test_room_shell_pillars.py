"""
Pillars in a stored room (slice 45, backlog #55): the shell model, hand edits and a scan applied again.

What is checked: a round or box pillar is added inside the walls and refused
outside them; sizes, heights and bases are held to their limits; an edit keeps
what is left out and changing nothing is no change; a delete of a scanned
pillar leaves a record; and keep_hand_pillars keeps what a person set.
"""

import pytest

from app.services.room_scan.edit import ShellEditError
from app.services.room_scan.pillars import (
    DELETED_PILLARS_KEY, add_pillar, delete_pillar, edit_pillar, keep_hand_pillars, pillar_points, pillar_top,
    pillar_words,
)


def room(**extra):
    shell = {"source": "scan", "room": {"width": 10.0, "depth": 8.0, "height": 4.0}, "risers": []}
    shell.update(extra)
    return shell


L_OUTLINE = [{"x": -5, "z": -4}, {"x": 5, "z": -4}, {"x": 5, "z": 0}, {"x": 0, "z": 0}, {"x": 0, "z": 4},
             {"x": -5, "z": 4}]


def scanned(name, x, z, radius=0.2):
    return {"name": name, "shape": "round", "center_x": x, "center_z": z, "radius": radius, "base_height": 0.0,
            "suggested": True, "basis": "scan: taken for a pillar"}


class TestAdd:

    def test_a_round_pillar_goes_at_the_end_marked_as_a_persons(self):
        shell = room()
        edited, item, index = add_pillar(shell, center_x=1.0, center_z=-2.0, radius=0.25)
        assert index == 0 and edited["pillars"] == [item]
        assert item["shape"] == "round" and item["radius"] == 0.25 and item["name"] == "Pillar 1"
        assert item["added_by_hand"] is True and item["suggested"] is False and item["basis"] == "Added by hand."
        assert "height" not in item and item["base_height"] == 0.0
        assert pillar_top(edited, item) == 4.0
        assert "pillars" not in shell, "the shell given is never changed"

    def test_a_box_pillar_keeps_its_heading_and_sides(self):
        _, item, _ = add_pillar(room(), shape="box", center_x=0, center_z=0, width=0.6, depth=0.4, heading_deg=120)
        assert (item["width"], item["depth"], item["heading_deg"]) == (0.6, 0.4, -60.0)
        assert "radius" not in item

    @pytest.mark.parametrize("fields, words", [
        ({"center_x": 4.9, "center_z": 0, "radius": 0.3}, "outside the walls"),
        ({"center_x": 6.0, "center_z": 0, "radius": 0.3}, "the middle of the pillar"),
        ({"center_x": 0, "center_z": 0, "radius": 2.0}, "radius"),
        ({"center_x": 0, "center_z": 0, "radius": 0.01}, "radius"),
        ({"center_x": 0, "center_z": 0, "radius": 0.2, "height": 5.0}, "height"),
        ({"center_x": 0, "center_z": 0, "radius": 0.2, "base_height": 3.8}, "lower base"),
        ({"center_x": 0, "center_z": 0, "radius": 0.2, "base_height": 1.0, "height": 3.5}, "between 0.5 m and 3 m"),
        ({"center_x": 0, "center_z": 0, "radius": 0.2, "shape": "hexagon"}, "round, box"),
        ({"center_x": 0, "center_z": 0, "width": 0.4}, "not a width"),
        ({"center_x": 0, "center_z": 0, "shape": "box", "width": 0.4}, "width and a depth"),
        ({"center_x": 0, "radius": 0.2}, "center_x and center_z"),
        ({"center_x": float("inf"), "center_z": 0, "radius": 0.2}, "number"),
        ({"center_x": 0, "center_z": 0, "radius": 0.2, "length": 3.0}, "length"),
    ])
    def test_refused_in_a_sentence(self, fields, words):
        with pytest.raises(ShellEditError) as e:
            add_pillar(room(), **fields)
        assert e.value.status == 422 and words in e.value.detail

    def test_the_notch_of_an_l_is_outside_the_walls(self):
        shell = room()
        shell["room"]["outline"] = L_OUTLINE
        add_pillar(shell, center_x=-2.0, center_z=2.0, radius=0.3)
        with pytest.raises(ShellEditError, match="outside the walls"):
            add_pillar(shell, center_x=2.5, center_z=2.0, radius=0.3)

    def test_no_scanned_room_is_404(self):
        with pytest.raises(ShellEditError) as e:
            add_pillar({"source": "demo"}, center_x=0, center_z=0, radius=0.2)
        assert e.value.status == 404

    def test_a_height_up_to_the_ceiling_is_stored_as_none(self):
        _, item, _ = add_pillar(room(), center_x=0, center_z=0, radius=0.2, base_height=1.0, height=3.0)
        assert "height" not in item and item["base_height"] == 1.0
        _, item, _ = add_pillar(room(), center_x=0, center_z=0, radius=0.2, height=2.5)
        assert item["height"] == 2.5


class TestEditAndDelete:

    def shell(self):
        return room(pillars=[scanned("Pillar 1", 1.0, 1.0)])

    def test_a_move_marks_it_and_keeps_its_size(self):
        before = self.shell()
        edited, item = edit_pillar(before, 0, center_x=2.0)
        assert (item["center_x"], item["center_z"], item["radius"]) == (2.0, 1.0, 0.2)
        assert item["suggested"] is False and "Moved by hand." in item["basis"]
        assert pillar_words(before["pillars"][0], item) == "Pillar 1 moved"
        assert before["pillars"][0]["center_x"] == 1.0

    def test_a_shape_change_takes_its_size_from_the_other_shape(self):
        edited, item = edit_pillar(self.shell(), 0, shape="box")
        assert (item["shape"], item["width"], item["depth"], item["heading_deg"]) == ("box", 0.4, 0.4, 0.0)
        assert "radius" not in item and "Resized by hand." in item["basis"]
        _, back = edit_pillar(edited, 0, shape="round")
        assert back["radius"] == 0.2 and "width" not in back

    def test_the_same_values_change_nothing(self):
        before = self.shell()
        edited, item = edit_pillar(before, 0, center_x=1.0, radius=0.2)
        assert edited is before and pillar_words(before["pillars"][0], item) is None

    def test_an_edit_outside_the_walls_is_refused_whole(self):
        with pytest.raises(ShellEditError, match="outside the walls"):
            edit_pillar(self.shell(), 0, center_x=4.9)

    def test_a_missing_index_is_404(self):
        with pytest.raises(ShellEditError) as e:
            edit_pillar(self.shell(), 3, center_x=0)
        assert e.value.status == 404 and "has 1" in e.value.detail

    def test_a_deleted_scanned_pillar_leaves_a_record_and_one_added_by_hand_none(self):
        shell, _, _ = add_pillar(self.shell(), center_x=-1, center_z=-1, radius=0.2)
        edited, removed = delete_pillar(shell, 0)
        assert removed["name"] == "Pillar 1" and len(edited["pillars"]) == 1
        assert edited[DELETED_PILLARS_KEY] == [{"name": "Pillar 1", "center_x": 1.0, "center_z": 1.0}]
        again, _ = delete_pillar(edited, 0)
        assert again[DELETED_PILLARS_KEY] == edited[DELETED_PILLARS_KEY]

    def test_a_box_footprint_is_turned_to_its_heading(self):
        item = {"shape": "box", "center_x": 0, "center_z": 0, "width": 2.0, "depth": 0.0001, "heading_deg": 90.0}
        points = pillar_points(item)
        assert max(abs(z) for _, z in points) == pytest.approx(1.0)
        assert max(abs(x) for x, _ in points) == pytest.approx(0.0, abs=1e-3)


class TestScanAppliedAgain:

    def test_what_a_person_set_is_kept_and_a_deleted_one_stays_deleted(self):
        old = room(pillars=[scanned("Pillar 1", 1.0, 1.0)])
        old, _, _ = add_pillar(old, name="Bar post", center_x=-3.0, center_z=2.0, radius=0.15)
        old, _ = edit_pillar(old, 0, center_x=1.2)
        old, _ = delete_pillar(old, 0)
        old = room(pillars=old["pillars"] + [], deleted_pillars=old[DELETED_PILLARS_KEY])
        new = room(pillars=[scanned("Pillar 1", 1.1, 1.0), scanned("Pillar 2", -3.1, 2.0), scanned("Pillar 3", 2.0, -2.0)])
        shell, notes = keep_hand_pillars(old, new)
        names = [item["name"] for item in shell["pillars"]]
        assert names == ["Pillar 3", "Bar post"]
        assert shell[DELETED_PILLARS_KEY] == old[DELETED_PILLARS_KEY]
        assert any("left out" in note for note in notes) and any("Bar post" in note for note in notes)

    def test_a_room_with_nothing_set_by_hand_is_the_new_reading(self):
        new = room(pillars=[scanned("Pillar 1", 0, 0)])
        shell, notes = keep_hand_pillars(room(pillars=[scanned("Pillar 1", 0, 0)]), new)
        assert shell is new and notes == []
        assert keep_hand_pillars(None, new) == (new, [])
