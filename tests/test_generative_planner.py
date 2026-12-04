"""Planning checks prove descriptions and actual image pixels change geometry."""
from __future__ import annotations

import base64
import copy
from io import BytesIO
import math

import numpy as np
from PIL import Image, ImageDraw, PngImagePlugin
import pytest

from backend.generative_planner import PlannerInputError, normalize_reference_image, plan_generated_part
from backend.generative_schema import validate_generic_document, resolve_document_parameters
from backend.generative_engine import build_generated


def image_uri(shape="square", holes=0, fmt="PNG", transparent=False):
    image = Image.new("RGBA" if transparent else "RGB", (200, 200), (255, 255, 255, 0) if transparent else "white")
    draw = ImageDraw.Draw(image)
    fill = (0, 0, 0, 255) if transparent else "black"
    if shape == "square":
        draw.rectangle((20, 20, 179, 179), fill=fill)
    elif shape == "l":
        draw.polygon([(20,20),(179,20),(179,79),(79,79),(79,179),(20,179)], fill=fill)
    elif shape == "circle":
        draw.ellipse((20,20,179,179), fill=fill)
    elif shape == "multiple":
        draw.rectangle((20,20,80,179), fill=fill)
        draw.rectangle((120,20,179,179), fill=fill)
    elif shape == "noise":
        rng = np.random.default_rng(123)
        image = Image.fromarray(np.uint8(rng.random((200,200,3))*255))
    for i in range(holes):
        x = 45 + i * 55
        draw.rectangle((x,70,x+24,94), fill=(255,255,255,0) if transparent else "white")
    encoded = BytesIO()
    image.save(encoded, format=fmt)
    mime = {"PNG":"image/png","JPEG":"image/jpeg","WEBP":"image/webp"}[fmt]
    return f"data:{mime};base64,{base64.b64encode(encoded.getvalue()).decode()}"


@pytest.mark.parametrize("prompt", ["帮我生成个螺丝", "帮我生成一个螺丝", "生成一个螺钉", "做一颗螺栓", "generate a screw"])
def test_simple_screw_has_explicit_defaults_and_thread_warning(prompt):
    result = plan_generated_part(prompt)
    assert not result["needsClarification"], result["questions"]
    document = validate_generic_document(result["document"])
    assert document.parameters == {"screwDiameter": 8, "screwLength": 40, "headDiameter": 15.2, "headHeight": 5.2}
    assert len(document.features) == 3
    assert result["assumptions"]
    assert "无真实螺纹" in " ".join(result["warnings"])


@pytest.mark.parametrize("prompt,diameter,length", [
    ("M8×40 六角头螺丝", 8, 40), ("螺栓 M12 x 60", 12, 60),
    ("螺丝直径6 长度20", 6, 20), ("螺丝 螺杆直径1cm 螺杆长度5cm", 10, 50),
])
def test_screw_dimensions_are_parsed(prompt, diameter, length):
    result = plan_generated_part(prompt)
    assert result["document"]["parameters"]["screwDiameter"] == diameter
    assert result["document"]["parameters"]["screwLength"] == length


def test_screw_all_dimensions_and_incremental_rebuild_preserve_single_solid():
    result = plan_generated_part("螺丝 M8x40 头部直径16 头高6")
    document = result["document"]
    assert document["parameters"]["screwDiameter"] == 8
    for head_diameter, length in [(16, 40), (20, 60)]:
        document["parameters"].update(headDiameter=head_diameter, screwLength=length)
        built = build_generated(document, exports=("mesh",))
        expected = math.pi * 4**2 * length + 3 * math.sqrt(3) / 8 * head_diameter**2 * 6
        assert built["status"] == "ok", built
        assert built["stats"]["valid"] and built["stats"]["solidCount"] == 1
        assert built["stats"]["volumeMm3"] == pytest.approx(expected)
        assert built["stats"]["bboxMm"]["x"] == pytest.approx(head_diameter)
        assert built["stats"]["bboxMm"]["z"] == pytest.approx(length + 6)
    assert built["stats"]["cacheHits"] == 0  # Both changed source branches are recomputed.


@pytest.mark.parametrize("prompt", ["螺丝 M0x40", "螺丝 M8x0", "螺丝 M8x40 头径6", "螺丝 M8x1999 头高10", "螺丝 M8x40 生成真实螺纹", "螺纹轴长度100mm", "内六角螺丝M8x40"])
def test_invalid_or_unsupported_screw_is_not_silently_built(prompt):
    result = plan_generated_part(prompt)
    assert result["needsClarification"]
    assert result["document"] is None


def test_screw_fast_route_does_not_capture_plate_bolt_holes():
    result = plan_generated_part("安装板 长120 宽80 厚8 四个螺栓孔 孔径8 横向孔距90 纵向孔距50")
    assert result["intent"] == "plate"
    assert result["document"] is not None


@pytest.mark.parametrize("prompt,ops,expected", [
    ("生成安装板，长120，宽80，厚8，四个孔，孔径8，横向孔距90，纵向孔距50", {"box","cylinder","union","cut"}, {"width":120,"depth":80,"thickness":8,"holeCount":4}),
    ("阶梯轴 第一段直径30长50，第二段直径20长60", {"revolve_profile"}, {"segment1Diameter":30,"segment2Length":60}),
    ("生成圆环 外径80 内径40 厚8", {"cylinder","cut"}, {"outerDiameter":80,"innerDiameter":40}),
    ("顶部开口壳体 长160 宽120 高80 壁厚4", {"box","shell"}, {"wallThickness":4}),
    ("L型支架 底板长120 底板宽80 底板厚8 立板高90 立板厚8", {"box","union"}, {"wallHeight":90}),
    ("直齿齿轮 模数2 齿数24 厚12 中心孔20", {"polygon_extrude","cylinder","cut"}, {"module":2,"toothCount":24}),
    ("法兰 外径100 厚12 中心孔30 六个孔 孔径8 分度圆80", {"cylinder","circular_pattern","cut"}, {"holeCount":6,"pitchDiameter":80}),
    ("安装板 12×8×0.8cm", {"box"}, {"width":120,"depth":80,"thickness":8}),
])
def test_description_creates_valid_general_feature_graph(prompt,ops,expected):
    result = plan_generated_part(prompt)
    assert result["needsClarification"] is False, result["questions"]
    document = validate_generic_document(result["document"])
    assert document.schemaVersion == "2.0"
    assert {node.op for node in document.features} == ops
    for key,value in expected.items():
        assert document.parameters[key] == value
    assert "template" not in result["document"]
    assert all(item["source"] and 0 <= item["confidence"] <= 1 for item in result["parameters"])


@pytest.mark.parametrize("prompt", ["做一个很炫的未来机器人", "安装板 长120 宽80", "圆环 外径80 厚8", "壳体 长100 宽80 高50 壁厚3", "安装板 长120 宽80 厚8 四个孔 孔径8", "安装板 长120 宽80 厚8，加键槽", "安装板 长120 宽80 厚8，加圆柱凸台", "齿轮 模数2 齿数12 厚10", "斜齿轮 模数2 齿数24 厚10"])
def test_missing_or_unsupported_geometry_asks_instead_of_fabricating(prompt):
    result = plan_generated_part(prompt)
    assert result["document"] is None
    assert result["needsClarification"] is True
    assert result["questions"]


def test_confirmed_missing_dimensions_resume_plan():
    initial = plan_generated_part("安装板 长120 宽80")
    assert [q["field"] for q in initial["questions"]] == ["thickness"]
    final = plan_generated_part("安装板 长120 宽80", hints={"thickness":6})
    assert final["document"]["parameters"]["thickness"] == 6
    assert next(p for p in final["parameters"] if p["field"] == "thickness")["source"] == "user_hint"


def test_named_length_and_width_do_not_depend_on_text_order():
    result = plan_generated_part("安装板，宽度80，长度120，厚度8")
    assert result["document"]["parameters"]["width"] == 120
    assert result["document"]["parameters"]["depth"] == 80


def test_ui_baseplate_boss_and_distinct_bores_are_all_retained():
    prompt = "生成铝制底板：140×90×12 mm，中央 Ø32 通孔，四角 Ø6 通孔，孔中心距板边 12 mm。顶面中央增加 Ø50、高 18 mm 的圆柱凸台，中央孔贯穿凸台。"
    result = plan_generated_part(prompt)
    assert not result["needsClarification"],result["questions"]
    parameters = result["document"]["parameters"]
    assert parameters["bossDiameter"] == 50
    assert parameters["centralBoreDiameter"] == 32
    assert parameters["holeDiameter"] == 6
    assert parameters["holeCount"] == 4
    built = build_generated(result["document"],exports=("mesh",))
    assert built["status"] == "ok",built
    expected_volume = 140*90*12 + math.pi*(25**2)*18 - math.pi*(16**2)*30 - 4*math.pi*3**2*12
    assert built["stats"]["volumeMm3"] == pytest.approx(expected_volume)


def test_missing_central_bore_dimension_does_not_drop_hole():
    result = plan_generated_part("底板 长140 宽90 厚12 中央通孔")
    assert result["needsClarification"]
    assert result["document"] is None
    assert result["questions"][0]["field"] == "centralBoreDiameter"


def test_plate_source_edits_recompute_boss_hole_tools_and_positions():
    prompt = "底板：140×90×12 mm，中央 Ø32 通孔，四角 Ø6 通孔，孔中心距板边 12 mm。顶面中央增加 Ø50、高 18 mm 的圆柱凸台，中央孔贯穿凸台。"
    original = plan_generated_part(prompt)["document"]
    modified = copy.deepcopy(original)
    modified["parameters"].update(thickness=20,holeEdgeMargin=18)
    resolved = resolve_document_parameters(validate_generic_document(modified))
    assert resolved["hole1X"] == -52
    assert resolved["hole1Y"] == -27
    assert resolved["holeCutHeight"] == 22
    assert resolved["centralBoreCutHeight"] == 40
    assert not set(modified["parameters"]) & set(modified["parameterExpressions"])
    built = build_generated(modified,exports=("mesh",))
    assert built["status"] == "ok",built
    expected_volume = 140*90*20 + math.pi*(25**2)*18 - math.pi*(16**2)*38 - 4*math.pi*3**2*20
    assert built["stats"]["volumeMm3"] == pytest.approx(expected_volume)
    assert built["stats"]["bboxMm"]["z"] == pytest.approx(38)


def test_stepped_axis_length_edit_moves_all_following_segments():
    document = plan_generated_part("阶梯轴 第一段直径30长50，第二段直径20长60，第三段直径12长30")["document"]
    document["parameters"]["segment1Length"] = 70
    document["parameters"]["segment2Diameter"] = 24
    resolved = resolve_document_parameters(validate_generic_document(document))
    assert resolved["segment2StartZ"] == 70
    assert resolved["segment2EndZ"] == 130
    assert resolved["segment3EndZ"] == 160
    assert resolved["segment2Radius"] == 12
    built = build_generated(document,exports=("mesh",))
    assert built["status"] == "ok",built
    assert built["stats"]["bboxMm"]["z"] == pytest.approx(160)
    expected = math.pi*(15**2*70 + 12**2*60 + 6**2*30)
    assert built["stats"]["volumeMm3"] == pytest.approx(expected)


def test_sampled_image_and_gear_shape_controls_persist_readonly():
    image_plan = plan_generated_part("正视轮廓 总宽100 总高100 厚8",image_uri())
    assert image_plan["document"]["readOnlyParameters"] == ["width","height"]
    gear_plan = plan_generated_part("直齿轮 模数2 齿数24 厚12 中心孔20")
    assert set(gear_plan["document"]["readOnlyParameters"]) == {"module","toothCount","pressureAngle","outerDiameter"}


def test_image_attached_cannot_be_silently_ignored():
    result = plan_generated_part("安装板 长100 宽100 厚8", image_uri())
    assert result["requiresVisionProvider"] is True
    assert result["document"] is None
    assert result["imageEvidence"]["width"] == 200
    assert "dataBase64" not in result["imageEvidence"]


@pytest.mark.parametrize("fmt", ["PNG","JPEG","WEBP"])
def test_image_normalization_decodes_and_strips_metadata(fmt):
    normalized = normalize_reference_image(image_uri(fmt=fmt))
    assert normalized["mimeType"] == "image/png"
    assert normalized["inputMimeType"] == {"PNG":"image/png","JPEG":"image/jpeg","WEBP":"image/webp"}[fmt]
    with Image.open(BytesIO(base64.b64decode(normalized["dataBase64"]))) as image:
        assert image.format == "PNG"
        assert not image.info


def test_image_object_contract_and_metadata_strip():
    source = Image.new("RGB", (20,20), "white")
    meta = PngImagePlugin.PngInfo()
    meta.add_text("private", "secret note")
    out = BytesIO()
    source.save(out,format="PNG",pnginfo=meta)
    normalized = normalize_reference_image({"mimeType":"image/png","dataBase64":base64.b64encode(out.getvalue()).decode()})
    with Image.open(BytesIO(base64.b64decode(normalized["dataBase64"]))) as image:
        assert "private" not in image.info


@pytest.mark.parametrize("value", ["https://example.com/private.jpg","C:/private.png","data:text/plain;base64,AAAA",{"mimeType":"image/png","dataBase64":"garbage=="}, {"mimeType":"image/jpeg","dataBase64":image_uri().split(",",1)[1]}, []], ids=["remote","path","mime","base64","mismatch","array"])
def test_unsafe_or_invalid_image_input_rejected(value):
    with pytest.raises(PlannerInputError):
        normalize_reference_image(value)


def test_oversized_image_input_rejected_before_decode():
    with pytest.raises(PlannerInputError, match="8 MiB"):
        normalize_reference_image("data:image/png;base64," + "a" * 12_000_000)


@pytest.mark.parametrize("hints", [{"thickness":True},{"thickness":float("nan")},{"thickness":"os.system('echo bad')"}, [1,2]])
def test_hints_are_numeric_data_only(hints):
    with pytest.raises(PlannerInputError):
        plan_generated_part("安装板 长100 宽80", hints=hints)


def test_image_contours_change_with_actual_pixels_not_preset():
    prompt = "按正视轮廓生成平面零件，总宽100，总高100，厚8"
    square = plan_generated_part(prompt,image_uri("square"))
    lshape = plan_generated_part(prompt,image_uri("l"))
    assert not square["needsClarification"],square["questions"]
    assert not lshape["needsClarification"],lshape["questions"]
    square_points = square["document"]["features"][0]["params"]["points"]
    l_points = lshape["document"]["features"][0]["params"]["points"]
    assert len(square_points) == 4
    assert len(l_points) == 6
    assert square_points != l_points
    square_solid = build_generated(square["document"],exports=("mesh",))
    l_solid = build_generated(lshape["document"],exports=("mesh",))
    assert square_solid["status"] == "ok"
    assert l_solid["status"] == "ok"
    assert square_solid["stats"]["volumeMm3"] == pytest.approx(80000)
    assert l_solid["stats"]["volumeMm3"] == pytest.approx(48750)


@pytest.mark.parametrize("transparent", [False,True])
def test_image_internal_holes_preserved(transparent):
    result = plan_generated_part("正视轮廓 总宽100 总高100 厚8",image_uri(holes=2,transparent=transparent))
    assert not result["needsClarification"],result["questions"]
    assert result["imageEvidence"]["holes"] == 2
    assert result["imageEvidence"]["used"] is True
    assert result["imageEvidence"]["mode"] == "silhouette-extrusion"
    assert sum(f["op"] == "cut" for f in result["document"]["features"]) == 2
    built = build_generated(result["document"],exports=("mesh",))
    assert built["status"] == "ok"
    assert built["stats"]["volumeMm3"] == pytest.approx((10000-2*(25*100/160)**2)*8)


@pytest.mark.parametrize("shape", ["blank","multiple","noise"])
def test_image_contour_rejects_unsuitable_input(shape):
    result = plan_generated_part("正视轮廓 总宽100 总高100 厚8",image_uri(shape))
    assert result["document"] is None
    assert result["needsClarification"]
    assert any(q["field"] == "image" for q in result["questions"])


def test_image_contour_requires_three_physical_dimensions():
    result = plan_generated_part("正视轮廓 总宽100 厚8",image_uri())
    assert result["needsClarification"]
    assert result["document"] is None
    assert [q["field"] for q in result["questions"]] == ["height"]


def test_image_contour_rejects_mismatched_aspect_ratio():
    result = plan_generated_part("正视轮廓 总宽100 总高50 厚8",image_uri())
    assert result["needsClarification"]
    assert "比例" in result["questions"][0]["reason"]


def test_involute_approximation_builds_real_solid():
    result = plan_generated_part("直齿轮 模数2 齿数24 厚12 中心孔20")
    assert len(result["document"]["features"][0]["params"]["points"]) <= 512
    assert "制造公差未验收" in result["warnings"][0]
    built = build_generated(result["document"],exports=("mesh",))
    assert built["status"] == "ok",built
    assert built["stats"]["solidCount"] == 1
    assert built["stats"]["volumeMm3"] > 10000

