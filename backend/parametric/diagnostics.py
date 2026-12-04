"""Public error contract. Never forward exception text or rejected input."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ERRORS = {
    "DOCUMENT_INVALID": ("参数化文档不符合协议", "检查字段类型、单位和允许范围"),
    "DUPLICATE_ID": ("对象 ID 重复", "为新对象创建新的 UUID，保留已有对象 ID"),
    "ID_REUSED": ("已删除对象的 ID 不可用于新对象", "创建新的 UUID；恢复原对象请使用撤销"),
    "UNKNOWN_FEATURE": ("特征类型未注册", "使用特征合同中已实现的类型"),
    "UNKNOWN_INPUT": ("特征输入不存在", "恢复输入特征或修改依赖"),
    "UNKNOWN_SKETCH": ("草图输入不存在", "恢复草图或重新指定草图输入"),
    "UNKNOWN_REFERENCE": ("几何引用不存在", "恢复引用或重新选择引用"),
    "REFERENCE_OWNER": ("引用的所属特征不匹配", "为当前特征创建独立引用"),
    "REFERENCE_UNSUPPORTED": ("当前编译器尚未支持此几何引用", "等待引用解析器接入；不能用临时面边序号替代"),
    "REFERENCE_LOST": ("目标几何引用已失效", "重新选择目标面、边或顶点"),
    "REFERENCE_AMBIGUOUS": ("目标引用对应多个候选", "重新选择目标或增加方向和邻接约束"),
    "DEPENDENCY_CYCLE": ("设计存在循环依赖", "移除导致循环的输入或引用"),
    "SUPPRESSED_DEPENDENCY": ("活动特征依赖被抑制的特征", "恢复上游特征或抑制依赖它的后代"),
    "OUTPUT_INVALID": ("最终输出不存在或被抑制", "指定一个活动的实体特征作为输出"),
    "PARAMETER_INVALID": ("参数或表达式无效", "检查有限数值、尺寸范围、参数引用和表达式依赖"),
    "FEATURE_INPUT_INVALID": ("特征输入或参数不符合注册合同", "按特征合同补充必需参数并检查输入数量"),
    "SKETCH_UNSUPPORTED": ("草图求解尚未接入当前编译器", "等待草图求解阶段完成，保留原草图数据"),
    "SKETCH_ENTITY_INVALID": ("草图实体无效", "检查实体类型、坐标、半径和退化几何"),
    "SKETCH_SELF_INTERSECTING": ("草图轮廓存在自交", "调整相交线段，或将辅助几何切换为 construction"),
    "SKETCH_CONSTRAINT_INVALID": ("草图约束无效", "检查约束类型、实体数量、参数和实体引用"),
    "SKETCH_PARAMETER_INVALID": ("草图参数绑定无效", "检查尺寸参数是否存在、有限且使用 mm 单位"),
    "SKETCH_OVER_CONSTRAINED": ("草图过约束", "删除重复或相互独立的约束，保留必要尺寸"),
    "SKETCH_INCONSISTENT": ("草图约束无解", "检查冲突尺寸、方向约束和固定实体"),
    "SKETCH_UNDER_CONSTRAINED": ("草图欠约束", "继续添加定位、尺寸或固定约束；草图可预览但不能宣称完全约束"),
    "SKETCH_SOLVER_FAILED": ("草图求解器未完成", "保留原始几何，检查失败约束后重试"),
    "SKETCH_PROFILE_INVALID": ("草图轮廓无法形成单一实体", "检查闭合端点、轮廓嵌套关系和内孔位置"),
    "SKETCH_PROFILE_UNSUPPORTED": ("当前实体特征暂不支持该草图几何", "先使用闭合直线和圆；圆弧特征将在后续 C 阶段接入"),
    "SKETCH_EDIT_INVALID": ("草图编辑操作无效", "检查选中的实体、点位和编辑参数"),
    "COMPILATION_FAILED": ("特征编译失败", "检查特征输入；若仍失败请保存文档供开发人员排查"),
    "EXECUTION_FAILED": ("实体特征执行失败", "检查相交关系和尺寸；上一次有效版本仍保留"),
    "FINAL_SOLID_INVALID": ("最终实体无效或不连通", "融合独立实体或拆分为独立零件"),
    "CUT_NO_EFFECT": ("切除没有移除材料", "检查切除工具的位置、方向和深度"),
    "FILLET_FAILED": ("圆角执行失败", "减小圆角半径并检查目标边"),
    "CHAMFER_FAILED": ("倒角执行失败", "减小倒角距离并检查目标边"),
    "SHELL_FAILED": ("抽壳执行失败", "减小壁厚并检查开口面"),
    "EXTENT_LIMIT": ("实体超出工程范围", "将尺寸和坐标限制在 2000 mm 工程范围内"),
    "TRANSACTION_STATE": ("事务状态不允许此操作", "重新开始编辑事务"),
    "TRANSACTION_CONFLICT": ("设计版本已变化，编辑结果未提交", "基于最新版本重新编辑"),
    "TRANSACTION_FAILED": ("编辑未能完成，已保留上一有效版本", "检查特征诊断后重新编辑"),
    "HISTORY_EMPTY": ("没有可撤销或重做的事务", "完成一次有效编辑后重试"),
    "MIGRATION_UNSUPPORTED": ("此文档无法无损转换", "保留原文档并使用对应版本接口"),
}

SafeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_\-]{1,64}$")]
SafeField = Annotated[str, StringConstraints(max_length=200, pattern=r"^[A-Za-z0-9_.\[\]\-]+$")]


class Diagnostic(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    code: str
    severity: Literal["error", "warning"] = "error"
    featureId: SafeId | None = None
    entityId: SafeId | None = None
    operation: SafeId = "validate"
    phase: Literal["validate", "migrate", "compile", "dependency", "execute", "transaction", "solve", "reference-resolve"] = "validate"
    field: SafeField | None = None
    referenceId: SafeId | None = None
    constraintId: SafeId | None = None
    message: str
    suggestion: str
    recoverable: bool = True


def diagnostic(code: str, *, featureId=None, entityId=None, operation="validate", phase="validate", field=None, referenceId=None, constraintId=None,
               severity="error", recoverable=True) -> Diagnostic:
    """Only fixed catalogue messages and bounded structural locations are public."""
    if code not in ERRORS:
        code = "EXECUTION_FAILED" if phase == "execute" else "DOCUMENT_INVALID"
    def safe_id(value):
        return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", value) else None
    # Field names may be attacker-controlled dict keys. Never reproduce them.
    safe_field = field if isinstance(field, str) and len(field) <= 200 and re.fullmatch(r"[A-Za-z0-9_.\[\]\-]+", field) else None
    message, suggestion = ERRORS[code]
    return Diagnostic(code=code, severity=severity, featureId=safe_id(featureId), entityId=safe_id(entityId), operation=safe_id(operation) or "validate", phase=phase,
                      field=safe_field, referenceId=safe_id(referenceId), constraintId=safe_id(constraintId), message=message, suggestion=suggestion,
                      recoverable=recoverable)


class ParametricError(ValueError):
    def __init__(self, code: str, **location):
        self.diagnostic = diagnostic(code, **location)
        super().__init__(self.diagnostic.message)

    def as_dict(self):
        return self.diagnostic.model_dump(mode="json")


def fail(code: str, **location):
    raise ParametricError(code, **location)
