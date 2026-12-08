"""서버 지식(ontology.py): 클래스 계층, 관계, 그리고 evaluator의 정책 판정·같은 용도 판정이 이 지식을 따르는지."""
import json

import ontology
import evaluator
from schemas import SceneObjectDto, ScenePayload


def obj(t, liquid=False, name=None):
    return SceneObjectDto.model_validate({"objectName": name or t, "semantic": {"objectType": t, "containsLiquid": liquid}})


CUP = obj("CoffeeCup", liquid=True)


def test_every_unity_object_type_has_a_class():
    from tools.check_stages import OBJECT_TYPES
    missing = [t for t in OBJECT_TYPES if t != "Unknown" and t not in ontology.TYPE_CLASS]
    assert missing == []
    assert ontology.class_of("Unknown") == "Thing"


def test_class_hierarchy():
    assert ontology.ancestors("LiquidSensitiveDevice") == ["LiquidSensitiveDevice", "ElectricalItem", "Thing"]
    assert ontology.is_a("Laptop", "ElectricalItem") and ontology.is_a("PowerStrip", "ElectricalItem")
    assert not ontology.is_a("Book", "ElectricalItem")
    assert ontology.class_path("Laptop") == "전기 물건 > 액체 노출 취약 전자기기"
    assert ontology.policy_types() == frozenset({"Laptop", "Phone", "OfficePhone", "Tablet", "Mouse", "Headphones", "PowerStrip"})


def test_relations_follow_classes_and_semantic_conditions():
    keys = lambda target, o: [r.key for r in ontology.relations_between(target, o)]  # noqa: E731
    assert keys(CUP, obj("Laptop")) == ["liquid_exposure"]
    assert keys(CUP, obj("Book")) == ["paper_wetting"]
    assert keys(CUP, obj("Tumbler", liquid=True)) == ["same_use"]
    assert keys(CUP, obj("Tumbler", liquid=False)) == []                         # 빈 텀블러
    assert keys(obj("CoffeeCup", liquid=False), obj("Laptop")) == []            # 빈 컵: 액체 노출 없음
    assert keys(CUP, obj("Plant")) == []


def test_evaluator_policy_and_same_use_come_from_ontology():
    assert evaluator.policy_class(obj("PowerStrip"), CUP) == "전원 기구"
    assert evaluator.policy_class(obj("Book"), CUP) == ""                       # 종이류: 사실만, 정책 아님
    assert evaluator.same_use_container(obj("Tumbler", liquid=True), CUP)
    assert not evaluator.same_use_container(obj("Plate"), CUP)


def test_ontology_facts_variant_adds_category_and_relations_to_llm_input():
    scene = ScenePayload.model_validate({
        "targetZone": {"centerX": 0, "centerZ": 0},
        "meta": {"spatialContext": "Office", "activityContext": "x"},
        "targetObject": {"objectName": "Cup", "semantic": {"objectType": "CoffeeCup", "containsLiquid": True}},
        "objects": [{"objectName": "L", "semantic": {"objectType": "Laptop"}}],
        "regions": [{"regionId": "Table_01.R0", "centroid": {"x": 0, "y": 0, "z": 0},
                     "distancesToObjects": [{"objectName": "L", "distance": 1.0}]}]})
    variant = frozenset({"safety-first", "additive-score", "ontology-facts"})
    plain = json.loads(evaluator.build_object_judgment_user_prompt(scene).split("\n")[1])["judgeTargets"][0]
    facts = json.loads(evaluator.build_object_judgment_user_prompt(scene, frozenset(), variant).split("\n")[1])["judgeTargets"][0]
    assert "category" not in plain
    assert facts["category"] == "전기 물건 > 액체 노출 취약 전자기기" and "침수" in facts["knownRelations"][0]
    no_sem = json.loads(evaluator.build_object_judgment_user_prompt(scene, frozenset({"semantic"}), variant).split("\n")[1])
    assert "category" not in no_sem["judgeTargets"][0]                         # 속성 제거 조건에서는 지식도 뺀다
    ctx = json.loads(evaluator.build_context_fit_user_prompt(scene, frozenset(), variant).split("\n")[1])["judgeTargets"][0]
    assert ctx["category"] and "knownRelations" not in ctx                     # 맥락 판단에는 분류만
    cup = evaluator.ontology_view(obj("Tumbler", liquid=True), CUP)
    assert cup["knownRelations"] == [evaluator.ONTOLOGY_NO_RELATION]          # 같은 용도(맥락 관계)는 위험 판단 입력에 넣지 않음
    assert "5. 물건 지식" in evaluator.build_object_judgment_prompt(scene, frozenset(), variant)
    assert "5. 물건 지식" not in evaluator.build_object_judgment_prompt(scene, frozenset(), frozenset({"safety-first"}))


def test_ontology_floor_raises_paper_judgment_but_never_lowers():
    from schemas import ObjectContextFitJudgment
    scene = ScenePayload.model_validate({
        "targetZone": {"centerX": 0, "centerZ": 0}, "meta": {"spatialContext": "Study", "activityContext": "x"},
        "targetObject": {"objectName": "Cup", "semantic": {"objectType": "CoffeeCup", "containsLiquid": True}},
        "objects": [{"objectName": "B", "semantic": {"objectType": "Book"}}, {"objectName": "P", "semantic": {"objectType": "Plant"}},
                    {"objectName": "N", "semantic": {"objectType": "OpenNotebook"}}]})

    def j(name, risk, clearance, hazard="none"):
        return ObjectContextFitJudgment(objectName=name, displayName=name, isElectronic=False, basis="b", hazardType=hazard,
                                        risk=risk, requiredClearance=clearance, workArea="none", contextBasis="c", contextFit="neutral")
    judged = {"B": j("B", "low", "none"), "P": j("P", "low", "none"), "N": j("N", "high", "large", "spill")}
    out, raised = evaluator.apply_ontology_floors(judged, scene)
    assert (out["B"].hazardType, out["B"].risk, out["B"].requiredClearance) == ("spill", "low", "small")  # 정도는 그대로, 거리만 최소
    assert out["P"] is judged["P"]                                                  # 관계 없음: 그대로
    assert (out["N"].risk, out["N"].requiredClearance) == ("high", "large")         # 더 엄격한 판단은 낮추지 않음
    mid = evaluator.apply_ontology_floors({"B": j("B", "medium", "medium", "spill")}, scene)
    assert mid[1] == []                                                             # 맥락으로 올린 판단은 건드리지 않음
    assert [r["name"] for r in raised] == ["B"] and raised[0]["from"] == "none/low/none"
    strong, _ = evaluator.apply_ontology_floors(judged, scene, physical=True)            # 구조 분리: 지식 하한
    assert (strong["B"].risk, strong["B"].requiredClearance) == ("medium", "medium")
    assert (strong["N"].risk, strong["N"].requiredClearance) == ("high", "large")
    dry = scene.model_copy(update={"targetObject": scene.targetObject.model_copy(
        update={"semantic": scene.targetObject.semantic.model_copy(update={"containsLiquid": False})})})
    assert evaluator.apply_ontology_floors(judged, dry)[1] == []                    # 빈 컵이면 관계 없음
