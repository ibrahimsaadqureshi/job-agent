import pytest

from jobagent import reactions as rx
from jobagent.sheet import STATUS_CHOICES


def test_each_status_emoji_maps_to_its_status():
    assert rx.status_for(["white_check_mark"]) == "applied"
    assert rx.status_for(["-1"]) == "skipped"
    assert rx.status_for(["microphone"]) == "interviewing"
    assert rx.status_for(["x"]) == "rejected"
    assert rx.status_for(["tada"]) == "offer"


def test_every_mapped_status_is_a_sheet_dropdown_choice():
    assert set(rx.STAGES) <= set(STATUS_CHOICES)


@pytest.mark.parametrize(
    "names, expected",
    [
        (["-1", "white_check_mark"], "applied"),
        (["x", "white_check_mark"], "applied"),
        (["white_check_mark", "microphone"], "interviewing"),
        (["microphone", "tada", "x"], "offer"),
        (["x", "-1"], "rejected"),
    ],
)
def test_the_furthest_stage_wins(names, expected):
    assert rx.status_for(names) == expected


def test_request_and_unknown_emojis_set_no_status():
    assert rx.status_for(["page_facing_up", "incoming_envelope", "eyes"]) is None
    assert rx.status_for([]) is None


def test_reactions_seen_records_known_emojis_only_in_a_stable_order():
    assert rx.encode(["page_facing_up", "eyes", "white_check_mark", "incoming_envelope"]) == "applied,email,resume"
    assert rx.encode(["eyes"]) == ""


def test_skin_tones_and_aliases_count_as_the_same_emoji():
    assert rx.encode(["-1::skin-tone-3"]) == "skipped"
    assert rx.encode(["thumbsdown", "-1"]) == "skipped"
    assert rx.encode(["heavy_check_mark"]) == "applied"


def test_decode_ignores_spaces_and_junk():
    assert rx.decode(" applied , resume,,nonsense") == frozenset({"applied", "resume"})
    assert rx.decode("") == frozenset()


# --- decide: the "don't overwrite hand edits" rules --------------------------------------


def test_no_change_when_the_reaction_set_is_the_one_seen_last_time():
    assert rx.decide("new", "", []) is None
    assert rx.decide("applied", "applied", ["white_check_mark"]) is None


def test_a_new_status_reaction_changes_the_status_and_records_the_set():
    assert rx.decide("new", "", ["white_check_mark"]) == rx.Change(status="applied", reactions_seen="applied")


def test_a_status_edited_by_hand_survives_the_next_sync():
    # Synced as applied, then the owner typed "rejected" in the Sheet; the reactions didn't move.
    assert rx.decide("rejected", "applied", ["white_check_mark"]) is None


def test_a_hand_edit_survives_a_request_emoji_being_added():
    # Only 📄 is new: the reaction-derived stage is still "applied", so the hand edit stays.
    assert rx.decide("interviewing", "applied", ["white_check_mark", "page_facing_up"]) == rx.Change(
        status="interviewing", reactions_seen="applied,resume"
    )


def test_a_hand_edit_survives_a_lower_stage_emoji_being_added():
    assert rx.decide("offer", "applied", ["white_check_mark", "-1"]).status == "offer"


def test_a_further_stage_reaction_overrides_a_hand_edit():
    assert rx.decide("rejected", "applied", ["white_check_mark", "microphone"]).status == "interviewing"


def test_removing_every_status_emoji_keeps_the_status():
    assert rx.decide("applied", "applied", []) == rx.Change(status="applied", reactions_seen="")


def test_a_hand_set_status_that_already_matches_is_not_a_change_of_status():
    change = rx.decide("applied", "", ["white_check_mark"])
    assert change == rx.Change(status="applied", reactions_seen="applied")
