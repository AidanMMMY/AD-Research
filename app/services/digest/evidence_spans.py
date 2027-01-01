"""Daily and periodic extraction: the model selects a source span, never retypes a quotation."""

import json
import os


def enabled():
    return os.getenv("DIGEST_INDEXED_EVIDENCE", "1") == "1"


def select_evidence(call, kind, data, models, shared_news, extra_instruction=""):
    # Keep short context and timestamps visible but not selectable as standalone evidence.
    spans = {}
    allowed = {key: set() for key in data}

    def render(text, targets):
        lines = []
        for line in text.splitlines():
            for start in range(0, len(line), 120):
                part = line[start : start + 120]
                if len(part.strip()) < 4 or part.startswith("截至 "):
                    lines.append(part)
                    continue
                number = len(spans) + 1
                spans[number] = part
                for key in targets:
                    allowed[key].add(number)
                lines.append(f"[{number}] {part}")
        return "\n".join(lines)

    marker = "【见共用资讯包】"
    targets = [k for k, v in data.items() if shared_news and shared_news in v and k != "summary"]
    if len(targets) > 1 and all(marker not in text for text in data.values()):
        shared = render(shared_news, targets)
        packed = {}
        for key, value in data.items():
            if key in targets:
                before, _, after = value.partition(shared_news)
                packed[key] = "\n".join((render(before, [key]), marker, render(after, [key])))
            else:
                packed[key] = render(value, [key])
        payload = {"共用资讯包": shared, "核对项": packed}
    else:
        payload = {key: render(value, [key]) for key, value in data.items()}
    if not all(allowed.values()):
        raise ValueError("Missing selectable evidence")
    instruction = (
        "独立核对原料。每项选择最有代表性的事实片段，优先含日期、主体、数字或单位的证据，"
        "缺数据选择对应缺失说明。source 必须是该项原料行首方括号内的整数，禁止跨项借用。"
        "只有标记见共用资讯包的项可选共用包中的编号。不要只选栏目标题。"
        "给出独立判断及限制，勿抄写引文。仅输出单行 JSON，每项恰一次。"
        "每项只含 source 和 finding。finding 用60字内简短中文，避免英文引号、反斜杠和换行。"
        "用英文双引号包围键和字符串，source 不加引号。不要尾逗号或额外解释。"
        f"只输出 {len(data)} 项，对象的键必须恰为 {json.dumps(list(data), ensure_ascii=False)}。"
    )
    result = call(kind, instruction + extra_instruction, payload, models)
    if not isinstance(result, dict) or result.keys() != data.keys():
        raise InvalidSelection("missing_items")
    extracted = {}
    for key, item in result.items():
        if not isinstance(item, dict) or set(item) != {"source", "finding"}:
            raise InvalidSelection("missing_items")
        source = item["source"]
        if type(source) is not int or source not in allowed[key]:
            raise InvalidSelection("quote")
        # The normal quote length, single-line, original substring and finding checks still apply.
        extracted[key] = {"quote": spans[source], "finding": item["finding"]}
    return extracted


class InvalidSelection(ValueError):
    pass
