"""
OfficeCLI 版式库

定义参数化布局模板：封面、章节页、数据页、对比页、流程页、行业案例页、结论页。
主题只控制设计令牌（颜色、字体、间距），不依赖静态 PPT 模板文件。
"""

from pydantic import BaseModel, Field


class LayoutSlot(BaseModel):
    """布局插槽"""

    slot_id: str
    slot_type: str  # "title", "subtitle", "body", "chart", "image", "table", "icon", "list", "text"
    position: dict  # {x: float, y: float, width: float, height: float} in cm
    constraints: dict = Field(default_factory=dict)  # {max_text_length: int, min_font_size: int, ...}


class SlideLayout(BaseModel):
    """幻灯片版式定义"""

    name: str  # "cover", "section", "data", "comparison", "process", "case", "conclusion"
    description: str
    slots: list[LayoutSlot]  # 内容插槽
    design_tokens: dict = Field(default_factory=dict)  # 设计令牌


# 预定义版式
LAYOUT_LIBRARY = {
    "cover": SlideLayout(
        name="cover",
        description="封面页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 4, "width": 20, "height": 3},
                constraints={"max_text_length": 50, "min_font_size": 28},
            ),
            LayoutSlot(
                slot_id="subtitle",
                slot_type="subtitle",
                position={"x": 2, "y": 8, "width": 20, "height": 2},
                constraints={"max_text_length": 100, "min_font_size": 18},
            ),
            LayoutSlot(
                slot_id="author",
                slot_type="text",
                position={"x": 2, "y": 12, "width": 10, "height": 1},
                constraints={"max_text_length": 50, "min_font_size": 14},
            ),
        ],
    ),
    "section": SlideLayout(
        name="section",
        description="章节页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 3, "width": 20, "height": 3},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="icon",
                slot_type="icon",
                position={"x": 2, "y": 7, "width": 3, "height": 3},
            ),
            LayoutSlot(
                slot_id="description",
                slot_type="body",
                position={"x": 6, "y": 7, "width": 16, "height": 5},
                constraints={"max_text_length": 200, "min_font_size": 14},
            ),
        ],
    ),
    "data": SlideLayout(
        name="data",
        description="数据页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 1, "width": 20, "height": 2},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="chart",
                slot_type="chart",
                position={"x": 2, "y": 4, "width": 12, "height": 10},
            ),
            LayoutSlot(
                slot_id="metrics",
                slot_type="list",
                position={"x": 15, "y": 4, "width": 8, "height": 10},
                constraints={"max_items": 5, "min_font_size": 12},
            ),
        ],
    ),
    "comparison": SlideLayout(
        name="comparison",
        description="对比页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 1, "width": 20, "height": 2},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="left",
                slot_type="body",
                position={"x": 2, "y": 4, "width": 10, "height": 12},
                constraints={"max_text_length": 300, "min_font_size": 14},
            ),
            LayoutSlot(
                slot_id="right",
                slot_type="body",
                position={"x": 13, "y": 4, "width": 10, "height": 12},
                constraints={"max_text_length": 300, "min_font_size": 14},
            ),
        ],
    ),
    "process": SlideLayout(
        name="process",
        description="流程页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 1, "width": 20, "height": 2},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="steps",
                slot_type="list",
                position={"x": 2, "y": 4, "width": 20, "height": 12},
                constraints={"max_items": 7, "min_font_size": 14},
            ),
        ],
    ),
    "case": SlideLayout(
        name="case",
        description="行业案例页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 1, "width": 20, "height": 2},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="case_title",
                slot_type="subtitle",
                position={"x": 2, "y": 4, "width": 20, "height": 2},
                constraints={"max_text_length": 60, "min_font_size": 18},
            ),
            LayoutSlot(
                slot_id="case_body",
                slot_type="body",
                position={"x": 2, "y": 7, "width": 20, "height": 8},
                constraints={"max_text_length": 500, "min_font_size": 14},
            ),
            LayoutSlot(
                slot_id="takeaway",
                slot_type="text",
                position={"x": 2, "y": 16, "width": 20, "height": 2},
                constraints={"max_text_length": 100, "min_font_size": 14},
            ),
        ],
    ),
    "conclusion": SlideLayout(
        name="conclusion",
        description="结论页",
        slots=[
            LayoutSlot(
                slot_id="title",
                slot_type="title",
                position={"x": 2, "y": 2, "width": 20, "height": 3},
                constraints={"max_text_length": 40, "min_font_size": 24},
            ),
            LayoutSlot(
                slot_id="key_points",
                slot_type="list",
                position={"x": 2, "y": 6, "width": 20, "height": 8},
                constraints={"max_items": 5, "min_font_size": 14},
            ),
            LayoutSlot(
                slot_id="call_to_action",
                slot_type="text",
                position={"x": 2, "y": 15, "width": 20, "height": 2},
                constraints={"max_text_length": 100, "min_font_size": 14},
            ),
        ],
    ),
}


def get_layout(layout_name: str) -> SlideLayout | None:
    """获取版式定义"""
    return LAYOUT_LIBRARY.get(layout_name)


def get_layout_for_content_type(content_type: str) -> SlideLayout:
    """根据内容类型获取合适的版式"""
    type_to_layout = {
        "cover": "cover",
        "section": "section",
        "data": "data",
        "comparison": "comparison",
        "process": "process",
        "case": "case",
        "conclusion": "conclusion",
    }
    layout_name = type_to_layout.get(content_type, "section")
    return LAYOUT_LIBRARY[layout_name]


def apply_layout_to_slide(slide: dict, layout: SlideLayout) -> dict:
    """将版式应用到幻灯片，生成 officecli 命令"""
    commands = []

    for slot in layout.slots:
        content = slide.get(slot.slot_id)
        if content:
            # 根据 slot_type 确定元素类型
            element_type_map = {
                "title": "textbox",
                "subtitle": "textbox",
                "body": "textbox",
                "text": "textbox",
                "list": "textbox",
                "chart": "chart",
                "image": "picture",
                "icon": "shape",
                "table": "table",
            }
            element_type = element_type_map.get(slot.slot_type, "textbox")

            # 构建属性
            props = {
                "text": str(content),
                "x": f"{slot.position['x']}cm",
                "y": f"{slot.position['y']}cm",
                "width": f"{slot.position['width']}cm",
                "height": f"{slot.position['height']}cm",
            }

            # 添加约束相关的属性
            if "min_font_size" in slot.constraints:
                props["font_size"] = f"{slot.constraints['min_font_size']}pt"

            commands.append({
                "command": "add",
                "parent": "/slide[-1]",
                "type": element_type,
                "props": props,
            })

    return {"commands": commands}


def get_all_layout_names() -> list[str]:
    """获取所有可用版式名称"""
    return list(LAYOUT_LIBRARY.keys())
