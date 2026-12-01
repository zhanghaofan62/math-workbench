# -*- coding: utf-8 -*-
"""题目下发给学生前的统一清洗。

题库里有题目把**答案里的图**也内嵌进了题干 content（同一张图既在题干又在解析里），
发到学生端会直接暴露答案。讲义侧一直有这道过滤，BKT／闯关组的练习包也必须有。

规则实现放在 `mathbank.handout_text.strip_answer_duplicate_images`，这里只做批量入口。
"""

from __future__ import annotations

import re

from mathbank.handout_text import strip_answer_duplicate_images


def sanitize_question(question: dict) -> dict:
    """返回清洗后的题目 dict（不改原对象）。没有可去的图时原样返回。"""
    if not isinstance(question, dict):
        return question
    content = question.get("content") or ""
    # BKT 包里的解析字段叫 explanation，讲义侧叫 answer_markdown，两个都要看
    answer = "\n".join(str(question.get(key) or "") for key in
                        ("answer_markdown", "answer", "explanation"))
    if not content or not answer:
        return question
    cleaned, removed = strip_answer_duplicate_images(content, answer)
    answer_names = {
        url.rsplit("/", 1)[-1]
        for url in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", answer)
    }
    paths = question.get("image_paths")
    kept_paths = paths
    # 只有题干自己也带内嵌图时才过滤 image_paths：
    # 否则 image_paths 就是这道题唯一的配图，删掉会变成无图题
    if isinstance(paths, list) and answer_names and re.search(r"!\[", content):
        kept_paths = [
            path for path in paths
            if str(path).rsplit("/", 1)[-1] not in answer_names
        ]
    if not removed and kept_paths == paths:
        return question
    result = dict(question)
    if removed:
        result["content"] = cleaned
    if isinstance(paths, list):
        result["image_paths"] = kept_paths
    return result


def sanitize_package(payload: dict) -> dict:
    """就地清洗练习包里的每一道题，返回同一个 payload。"""
    if not isinstance(payload, dict):
        return payload
    questions = payload.get("questions")
    if isinstance(questions, list):
        for index, item in enumerate(questions):
            questions[index] = sanitize_question(item)
    return payload
