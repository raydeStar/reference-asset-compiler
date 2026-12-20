"""Video copies keep dense views byte-for-byte and refuse active facial animation."""

import pytest

from reference_asset_compiler.video_take import compact


def native():
    return {
        "buffers": [{"byteLength": 20}],
        "bufferViews": [dict(buffer=0, byteOffset=i * 4, byteLength=4) for i in range(5)],
        "accessors": [dict(bufferView=i) for i in range(4)],
        "meshes": [
            dict(
                weights=[0],
                extras=dict(targetNames=["blink"]),
                primitives=[dict(attributes={"POSITION": 2}, targets=[{"POSITION": 0}])],
            )
        ],
        "nodes": [dict(name="armature")],
        "animations": [
            dict(
                name="take",
                channels=[dict(target=dict(path="rotation"))],
                samplers=[dict(input=3, output=1)],
            )
        ],
        "skins": [dict(inverseBindMatrices=1)],
        "images": [dict(bufferView=4)],
    }


def test_compact_preserves_paint_bind_and_shared_track():
    doc = native()
    out = compact(doc, b"morfbindexyztimejpeg", ["take"])
    assert out == b"exyzjpegbindtime"
    assert doc["meshes"][0]["primitives"] == [dict(attributes={"POSITION": 0})]
    assert doc["images"] == [dict(bufferView=1)]
    assert doc["skins"][0]["inverseBindMatrices"] == 1
    assert doc["animations"][0]["samplers"] == [dict(input=2, output=1)]


def test_cannot_flatten_a_performance_or_substitute_a_clip():
    doc = native()
    with pytest.raises(ValueError):
        compact(doc, bytes(20), ["other"])
    doc = native()
    doc["animations"][0]["channels"][0]["target"]["path"] = "weights"
    with pytest.raises(ValueError):
        compact(doc, bytes(20))
    for collection in ("meshes", "nodes"):
        doc = native()
        doc[collection][0]["weights"] = [0.1]
        with pytest.raises(ValueError):
            compact(doc, bytes(20))
    with pytest.raises(ValueError):
        compact(native(), bytes(19))
