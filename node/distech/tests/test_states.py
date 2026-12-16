"""0.41.1: Learn reads the names of a point's states from the controller."""

import pytest

from volttron.driver.interfaces.distech.client import EclypseClient, decode_state_text


@pytest.mark.parametrize(
    "value,names",
    [
        ("[Off,Heating,Cooling]", ("Off", "Heating", "Cooling")),  # text-encoded, as a bulk read
        ("{Occupied, Unoccupied, Standby}", ("Occupied", "Unoccupied", "Standby")),
        ("Occupied;Unoccupied", ("Occupied", "Unoccupied")),
        ('["Off", "On, high"]', ("Off", "On, high")),  # JSON in a string keeps a comma in a name
        (["Off", "Heat", "Cool"], ("Off", "Heat", "Cool")),
        ([{"value": "Off"}, {"value": "On"}], ("Off", "On")),
        ({"1": "Off", "3": "Cool"}, ("Off", "", "Cool")),  # an unnamed state keeps its place
        ("[Off,,Cooling]", ("Off", "", "Cooling")),
        # nothing to read, an error in the value slot, or nothing that comes apart: no names
        (None, ()),
        ("", ()),
        ("errorClass=Property, errorCode=Unknown Property", ()),
        ({"errorClass": "property"}, ()),
        ("Occupied", ()),
        ("[,,]", ()),
        (7, ()),
    ],
)
def test_state_text_is_read_however_it_is_written(value, names):
    assert decode_state_text(value) == names


def test_v1_learn_reads_state_names_in_a_request_of_their_own(controller):
    c = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    assert objs[("multiStateValue", 2)].states == ("Off", "Heating", "Cooling")
    assert objs[("binaryValue", 3)].states == ("Unoccupied", "Occupied")  # (inactive, active)
    assert objs[("analogInput", 105)].states == ()
    asked = [
        {r["property"] for r in call[3]["propertyReferences"]}
        for call in controller.calls
        if call[1].endswith("read-property-multiple")
    ]
    # never mixed into the request that describes the objects
    assert {"stateText"} in asked and {"inactiveText", "activeText"} in asked
    assert not any("objectName" in props and "stateText" in props for props in asked)


def test_a_controller_with_no_state_names_is_still_learned(controller):
    for props in controller.objects.values():
        for name in ("stateText", "inactiveText", "activeText"):
            props.pop(name, None)  # the controller now answers each with an error in the value
    c = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    assert len(objs) == 5 and all(o.states == () for o in objs.values())
    assert objs[("multiStateValue", 2)].name == "Mode"


def test_a_refused_state_name_request_does_not_fail_learn(controller):
    real = controller._post

    def post(path, params, body):
        refs = body.get("propertyReferences", [])
        if any(r["property"] in ("stateText", "activeText") for r in refs):
            from tests.conftest import FakeResponse

            return FakeResponse(400, {"error": "unknown property"})
        return real(path, params, body)

    controller._post = post
    c = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    assert len(objs) == 5 and all(o.states == () for o in objs.values())


def test_a_binary_object_with_one_text_gets_a_plain_word_for_the_other(controller):
    del controller.objects[("binaryValue", 3)]["inactiveText"]
    c = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    assert objs[("binaryValue", 3)].states == ("inactive", "Occupied")


def test_v2_learn_reads_state_names_from_the_collection(v2controller):
    c = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    assert objs[("multiStateValue", 2)].states == ("Off", "Heating", "Cooling")
    assert objs[("binaryValue", 3)].states == ("Unoccupied", "Occupied")
    assert not any(m == "POST" for m, *_ in v2controller.calls)  # still one GET per type
