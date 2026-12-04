# CAD 示例（直接用内核建模）

这两个模型**不经过操作图**，直接用 Aegis 自己的 CadQuery / OCCT 内核写脚本构建，
用来验证"内核能力"和"操作图表达能力"之间的差距。

| 目录 | 模型 | 结果 |
| --- | --- | --- |
| `tesla_model.py` | 特斯拉风格轿车（1:1，4694 × 2076 × 1467 mm） | 9 个实体（车身 + 4 轮 + 后视镜等），实体体积 7.70 × 10⁹ mm³ |
| `art_chair.py` | 一体弯曲座背椅（582 × 470 × 1201 mm） | 单一实体，体积 2.20 × 10⁷ mm³ |

## 运行

```powershell
# 需要项目虚拟环境（CadQuery 2.8.0 + cadquery-ocp 7.9.3.1.1，Python 3.12）
.\.venv\Scripts\python.exe examples\cad\tesla_model.py   # -> tesla_model.step
.\.venv\Scripts\python.exe examples\cad\art_chair.py     # -> art_chair.step
```

`package_*.py` 会重新读回 STEP，产出三视图 SVG（调用 `backend/views.py`）和 STL：

```powershell
.\.venv\Scripts\python.exe examples\cad\package_tesla.py
.\.venv\Scripts\python.exe examples\cad\package_chair.py
```

## 预览

![轿车](previews/tesla_front.png)

![椅子](previews/chair_art.png)

## 为什么不在操作图里做

- 车身需要**周期样条截面**（`cq.Edge.makeSpline(periodic=True)`）才能做出连续的曲面过渡；
  操作图的 `loft` 只接受多边形截面，所以只能得到多面片近似。
- 车模是 9 个零件，操作图的默认构建路径要求"单一连通实体"（需要 `multi_body`/装配模式）。
- 椅子则相反：`sweep + loft + intersect + cut + fillet` 这五个算子就够，**属于现有 DSL 可表达的范畴**。

这些脚本同时也是判断"该不该给 DSL 加算子"的基准：能在脚本里 100 行内做出来的形状，
才值得再考虑把它沉淀成算子或概念模式模板。
