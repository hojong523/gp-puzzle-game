"""
ontology.py
- 배치 판단에 쓰는 물건 지식을 한곳에 모은 작은 온톨로지 (서버 지식).
  * 클래스: 물건 종류(ObjectSemantic.objectType)를 상위 개념으로 묶는다 (예: 노트북 -> 액체 노출 취약 전자기기 -> 전기 물건).
  * 속성: 새 필드를 만들지 않는다. Unity ObjectSemantic에 이미 있는 값(containsLiquid, temperature, isFragile, material)만 조건에 쓴다.
  * 관계: 목표 물체(컵)와 주변 물건 사이의 규칙. 효과는 세 가지다.
      policy  : 안전 정책 거리 필터를 적용한다 (서버 규칙, LLM 판단과 무관).
      context : 맥락 판단을 서버가 조정한다 (같은 용도의 음료 용기는 함께 쓰는 물건이 아님).
      fact    : 사실로만 알려 준다. 위험의 정도와 필요 거리는 LLM이 장면과 맥락을 보고 판단한다.
                하한(floor)이 있으면 비교 조건 ontology-floor에서 서버가 LLM 판단의 최솟값으로 적용한다.
- 역할 분담: 변하지 않는 지식(클래스, 관계)은 서버가 이 표로 적용하고, 맥락에 따라 달라지는 판단만 LLM이 한다.
- 이 표에 없는 물건 종류는 "물건"(최상위)이고, 어떤 관계도 적용되지 않는다 (LLM 판단만 쓴다).
"""
from dataclasses import dataclass
from typing import Optional

# 클래스: 이름 -> (상위 클래스, 한국어 이름)
CLASSES = {
    "Thing": (None, "물건"),
    "Container": ("Thing", "용기"),
    "DrinkContainer": ("Container", "음료 용기"),
    "ElectricalItem": ("Thing", "전기 물건"),
    "LiquidSensitiveDevice": ("ElectricalItem", "액체 노출 취약 전자기기"),
    "PowerDevice": ("ElectricalItem", "전원 기구"),
    "WorkItem": ("Thing", "작업 물건"),
    "PaperItem": ("WorkItem", "종이류"),
    "Stationery": ("WorkItem", "필기구"),
    "Tableware": ("Thing", "식기"),
    "Decor": ("Thing", "장식품"),
    "Textile": ("Thing", "직물"),
    "Support": ("Thing", "지지면"),
}

# 물건 종류(Unity ObjectType enum 이름) -> 클래스
TYPE_CLASS = {
    "CoffeeCup": "DrinkContainer",
    "Tumbler": "DrinkContainer",
    "Laptop": "LiquidSensitiveDevice",
    "Phone": "LiquidSensitiveDevice",
    "OfficePhone": "LiquidSensitiveDevice",
    "Tablet": "LiquidSensitiveDevice",
    "Mouse": "LiquidSensitiveDevice",
    "Headphones": "LiquidSensitiveDevice",
    "PowerStrip": "PowerDevice",
    "Book": "PaperItem",
    "OpenNotebook": "PaperItem",
    "Folder": "PaperItem",
    "PencilCase": "Stationery",
    "Plate": "Tableware",
    "Plant": "Decor",
    "Cushion": "Textile",
    "Table": "Support",
}

# 한국어 일반 명칭 (힌트 등 LLM 판단이 없는 물건을 화면에 부를 때)
TYPE_LABEL = {
    "CoffeeCup": "커피컵", "Tumbler": "텀블러", "Laptop": "노트북", "Phone": "스마트폰", "OfficePhone": "사무실 전화기",
    "Tablet": "태블릿", "Mouse": "마우스", "Headphones": "헤드폰", "PowerStrip": "멀티탭", "Book": "책",
    "OpenNotebook": "펼친 노트", "Folder": "서류철", "PencilCase": "필통", "Plate": "식기 트레이", "Plant": "화분",
    "Cushion": "쿠션", "Table": "테이블",
}


@dataclass(frozen=True)
class Relation:
    key: str
    subject: str          # 목표 물체의 클래스 (이 클래스이거나 하위 클래스)
    object: str           # 주변 물건의 클래스 (이 클래스이거나 하위 클래스)
    condition: str        # 속성 조건: "subject.containsLiquid", "both.containsLiquid", ""
    effect: str           # policy / context / fact
    label: str            # 한국어 설명 (프롬프트·문서·기록)
    floor: Optional[tuple] = None   # (hazardType, risk, requiredClearance): 이 관계가 성립하면 LLM 판단의 최솟값
    # 위험 판단이 맥락을 보지 않을 때(risk-no-context)의 하한. 맥락 차이가 없으므로 물건 지식 자체를 하한으로 둔다.
    physical_floor: Optional[tuple] = None


RELATIONS = (
    Relation("liquid_exposure", "Container", "ElectricalItem", "subject.containsLiquid", "policy",
             "액체가 쏟아지면 침수·고장·감전 위험 (안전 정책 거리 적용)"),
    Relation("paper_wetting", "Container", "PaperItem", "subject.containsLiquid", "fact",
             "액체가 쏟아지면 젖어서 손상", floor=("spill", "low", "small"),   # 최소 지식만: 정도는 LLM이 맥락으로 올린다
             physical_floor=("spill", "medium", "medium")),                     # 구조 분리: 종이류 위험은 지식으로 정한다
    Relation("same_use", "DrinkContainer", "DrinkContainer", "both.containsLiquid", "context",
             "같은 용도의 음료 용기라 함께 쓰는 물건이 아님"),
)


def class_of(object_type: str) -> str:
    return TYPE_CLASS.get(object_type, "Thing")


def ancestors(cls: str) -> list:
    """자기 자신부터 최상위까지 [cls, 상위, ..., Thing]."""
    out = []
    while cls is not None and cls in CLASSES:
        out.append(cls)
        cls = CLASSES[cls][0]
    return out


def is_a(object_type: str, cls: str) -> bool:
    return cls in ancestors(class_of(object_type))


def class_path(object_type: str) -> str:
    """'전기 물건 > 액체 노출 취약 전자기기' (최상위 '물건'은 뺀다)."""
    names = [CLASSES[c][1] for c in reversed(ancestors(class_of(object_type))) if c != "Thing"]
    return " > ".join(names) or CLASSES["Thing"][1]


def _semantic(obj):
    return getattr(obj, "semantic", None)


def _holds(condition: str, target, obj) -> bool:
    ts, os_ = _semantic(target), _semantic(obj)
    if condition == "subject.containsLiquid":
        return ts is not None and ts.containsLiquid
    if condition == "both.containsLiquid":
        return ts is not None and os_ is not None and ts.containsLiquid and os_.containsLiquid
    return condition == ""


def relations_between(target, obj, effect: Optional[str] = None) -> list:
    """목표 물체와 주변 물건 사이에 성립하는 관계 (클래스와 속성 조건을 모두 만족하는 것)."""
    ts, os_ = _semantic(target), _semantic(obj)
    if ts is None or os_ is None:
        return []
    return [r for r in RELATIONS
            if (effect is None or r.effect == effect) and is_a(ts.objectType, r.subject)
            and is_a(os_.objectType, r.object) and _holds(r.condition, target, obj)]


def types_of(cls: str) -> frozenset:
    """그 클래스(하위 포함)에 속하는 물건 종류."""
    return frozenset(t for t in TYPE_CLASS if is_a(t, cls))


def policy_types() -> frozenset:
    """액체가 든 목표 물체에 대해 정책 거리를 적용하는 물건 종류 (도구·문서용 요약)."""
    return frozenset(t for r in RELATIONS if r.effect == "policy" for t in types_of(r.object))


def describe() -> str:
    """사람이 읽는 온톨로지 요약 (문서·진단용)."""
    lines = ["[클래스]"]
    for cls, (parent, label) in CLASSES.items():
        members = sorted(t for t, c in TYPE_CLASS.items() if c == cls)
        lines.append(f"- {label} ({cls})" + (f" ⊂ {CLASSES[parent][1]}" if parent else "")
                     + (f": {', '.join(members)}" if members else ""))
    lines.append("[관계 (목표 물체 → 주변 물건)]")
    for r in RELATIONS:
        lines.append(f"- {r.key}: {CLASSES[r.subject][1]} → {CLASSES[r.object][1]} [{r.condition or '조건 없음'}] "
                     f"효과 {r.effect}: {r.label}")
    return "\n".join(lines)
