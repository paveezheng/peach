"""可解释、稳定且带多样性约束的相关推荐排序。"""
from __future__ import annotations

import hashlib
import heapq
import math
from collections.abc import Iterable, Mapping
from collections.abc import Callable
from dataclasses import dataclass

from . import interface_text


KINDS = ("creator", "performer", "series", "studio", "tag")


def _stable_key(seed: str, asset_id: int) -> str:
    return hashlib.sha256(f"{seed}:{asset_id}".encode("utf-8")).hexdigest()


def _sets(item: Mapping) -> dict[str, set[int]]:
    raw = item.get("entities") or {}
    return {kind: set(raw.get(kind) or ()) for kind in KINDS}


def _idf(items: Iterable[Mapping]) -> dict[int, float]:
    rows = list(items)
    total = max(1, len(rows))
    counts: dict[int, int] = {}
    for row in rows:
        raw = row.get("entities") or {}
        tags = raw.get("tag")
        if tags:
            for entity_id in tags:
                counts[entity_id] = counts.get(entity_id, 0) + 1
    return {entity_id: math.log((total + 1) / (count + 1)) + 1
            for entity_id, count in counts.items()}


def _weighted_jaccard(left: set[int], right: set[int], weights: Mapping[int, float]) -> float:
    if not left and not right:
        return 0.0
    if not left or not right or left.isdisjoint(right):
        return 0.0
    shared = left & right
    union = left | right
    return sum(weights.get(value, 1.0) for value in shared) / sum(
        weights.get(value, 1.0) for value in union
    )


def _feature(item: Mapping):
    """打分只用得到这三样。抽出来是因为 MMR 会对同一条候选反复算 closeness，
    每次都从 `entities` 重建五个集合的话，集合构造本身就成了主要开销。"""
    sets = _sets(item)
    year = item.get("year")
    duration = item.get("duration")
    return (
        sets,
        int(year) if year else None,
        float(duration) if duration else None,
    )


def _closeness_features(left, right, weights: Mapping[int, float]) -> float:
    a, left_year, left_duration = left
    b, right_year, right_duration = right
    score = 0.55 * _weighted_jaccard(a["tag"], b["tag"], weights)
    if a["creator"] and b["creator"] and not a["creator"].isdisjoint(b["creator"]):
        score += 0.45
    if a["series"] and b["series"] and not a["series"].isdisjoint(b["series"]):
        score += 0.24
    if a["performer"] and b["performer"] and not a["performer"].isdisjoint(b["performer"]):
        score += 0.18
    if a["studio"] and b["studio"] and not a["studio"].isdisjoint(b["studio"]):
        score += 0.12
    if left_year and right_year:
        diff = abs(left_year - right_year)
        if diff < 4:
            score += 0.04 - 0.01 * diff
    if left_duration and right_duration:
        if left_duration <= right_duration:
            score += 0.05 * (left_duration / right_duration)
        else:
            score += 0.05 * (right_duration / left_duration)
    return score


#: 推荐理由的 code，按列出的先后取前两条；文字在 `server:labels.related.<名字>`（ADR-0159）。
REASON_CODES = (
    ("creator", "labels.related.sameCreator"), ("series", "labels.related.sameSeries"),
    ("performer", "labels.related.samePerformer"), ("tag", "labels.related.similarTags"),
    ("studio", "labels.related.sameStudio"),
)
TAG_REASON_CODE = "labels.related.similarTags"


def reason_text(code: str) -> str:
    """一条推荐理由的 zh-CN 原文，放在 `why` 里给没更新的前端兜底。"""
    return interface_text.text(f"server:{code}")


def _reason_codes(a: Mapping[str, set[int]], b: Mapping[str, set[int]]) -> list[str]:
    return [code for kind, code in REASON_CODES if a[kind] and b[kind] and not a[kind].isdisjoint(b[kind])]


def _has_any_reason(a: Mapping[str, set[int]], b: Mapping[str, set[int]]) -> bool:
    return any(a[kind] and b[kind] and not a[kind].isdisjoint(b[kind]) for kind, _ in REASON_CODES)


def _reasons_features(a: Mapping[str, set[int]], b: Mapping[str, set[int]]) -> list[str]:
    return [reason_text(code) for code in _reason_codes(a, b)]


@dataclass(slots=True)
class _Entry:
    row: dict
    feature: tuple
    relevance: float
    key: str
    redundancy: float = 0.0
    evaluated_upto: int = 0


def _attach_selected_metadata(
    entry: _Entry,
    source_sets: Mapping[str, set[int]],
    weights: Mapping[int, float],
) -> dict:
    row = entry.row
    feat_sets = entry.feature[0]
    reasons = _reason_codes(source_sets, feat_sets)
    row["why"] = " · ".join(map(reason_text, reasons[:2]))
    row["why_codes"] = reasons[:2]
    # 「标签接近」本身说不出接近在哪：共同标签按 IDF 从稀有到常见交出去，由调用方换成名字。
    row["shared_tags"] = sorted(
        source_sets["tag"] & feat_sets["tag"],
        key=lambda tag: (-weights.get(tag, 1.0), tag),
    )
    row["related_score"] = round(entry.relevance, 4)
    return row


def _select_celf_mmr(
    entries: list[_Entry],
    want: int,
    diversity: float,
    source_sets: dict[str, set],
    weights: dict[tuple[str, object], float],
) -> list[dict]:
    """用惰性上界最大堆（CELF）求解精确 MMR（`diversity >= 0`）。"""
    heap: list[tuple[float, str, int]] = [
        (-entry.relevance, entry.key, idx) for idx, entry in enumerate(entries)
    ]
    heapq.heapify(heap)
    selected_features: list[tuple] = []
    selected: list[dict] = []
    while heap and len(selected) < want:
        _neg_score, key, idx = heapq.heappop(heap)
        entry = entries[idx]
        cur_len = len(selected_features)
        if entry.evaluated_upto < cur_len:
            red = entry.redundancy
            feat = entry.feature
            for sel_feat in selected_features[entry.evaluated_upto:cur_len]:
                closeness = _closeness_features(feat, sel_feat, weights)
                if closeness > red:
                    red = closeness
            entry.redundancy = red
            entry.evaluated_upto = cur_len
            new_neg = -(entry.relevance - diversity * red)
            if heap and (new_neg, key) > (heap[0][0], heap[0][1]):
                heapq.heappush(heap, (new_neg, key, idx))
                continue
        row = _attach_selected_metadata(entry, source_sets, weights)
        row["ranking_score"] = round(entry.relevance - diversity * entry.redundancy, 4)
        selected.append(row)
        selected_features.append(entry.feature)
    return selected


def _select_greedy_mmr(
    entries: list[_Entry],
    want: int,
    diversity: float,
    source_sets: dict[str, set],
    weights: dict[tuple[str, object], float],
) -> list[dict]:
    """负多样性参数下退回全池贪心更新。"""
    selected: list[dict] = []
    while entries and len(selected) < want:
        best = min(range(len(entries)), key=lambda index: (
            -(entries[index].relevance - diversity * entries[index].redundancy),
            entries[index].key,
        ))
        chosen = entries.pop(best)
        row = _attach_selected_metadata(chosen, source_sets, weights)
        row["ranking_score"] = round(chosen.relevance - diversity * chosen.redundancy, 4)
        selected.append(row)
        if len(selected) >= want:
            break
        for entry in entries:
            closeness = _closeness_features(entry.feature, chosen.feature, weights)
            if closeness > entry.redundancy:
                entry.redundancy = closeness
    return selected


def rank_related(source: Mapping, candidates: Iterable[Mapping], limit: int,
                 *, seed: str | None = None, diversity: float = 0.22,
                 order_by: str | None = None, descending: bool = True,
                 relevance_for: Callable[[Mapping], float] | None = None) -> list[dict]:
    """以 IDF 加权相关度选片，再用精确惰性上界堆（CELF-MMR）抑制连续出现的近重复作品。"""
    want = max(0, int(limit))
    if want == 0:
        return []
    source_id = int(source["id"])
    pool = [dict(candidate) for candidate in candidates if int(candidate["id"]) != source_id]
    if not pool:
        return []
    weights = _idf([source, *pool])
    source_feature = _feature(source)
    source_sets = source_feature[0]
    stable_seed = seed or str(source_id)

    entries: list[_Entry] = []
    for candidate in pool:
        feature = _feature(candidate)
        relevance = relevance_for(candidate) if relevance_for else _closeness_features(source_feature, feature, weights)
        if relevance <= 0:
            continue
        if not relevance_for and not _has_any_reason(source_sets, feature[0]):
            continue
        entries.append(_Entry(
            candidate, feature, relevance, _stable_key(stable_seed, int(candidate["id"])),
        ))

    if order_by:
        known = [entry for entry in entries if entry.row.get(order_by) not in (None, "")]
        unknown = [entry for entry in entries if entry.row.get(order_by) in (None, "")]
        known.sort(key=lambda entry: (entry.row[order_by], entry.key), reverse=descending)
        unknown.sort(key=lambda entry: entry.key)
        ordered = []
        for entry in (known + unknown)[:want]:
            row = _attach_selected_metadata(entry, source_sets, weights)
            row["ranking_score"] = row["related_score"]
            ordered.append(row)
        return ordered

    if diversity < 0:
        return _select_greedy_mmr(entries, want, diversity, source_sets, weights)
    return _select_celf_mmr(entries, want, diversity, source_sets, weights)
