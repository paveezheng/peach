"""浏览与详情：列表、版本组、分卷组、单条详情、筛面和标签编辑。

从 2372 行的 `web_contract` 拆出的最大一块。这一域的共同点不是「都在查 asset 表」，
而是**共用同一套可见性与展示口径**：`tag_not_hidden` 决定哪些标签算数、
`state_predicate` 决定「未看／稍后看／已标记」怎么翻成 SQL、`attach_jav_display_fields`
决定番号作品在卡片上叫什么。这几条一旦在不同页面漂开，同一部片在首页、女优页和
详情页会显示成三个样子，而每一页单独看都「对」。所以它们必须留在同一个模块里，
由 `web_entity`、`web_stats`、`web_batch` 反过来 import，而不是各自再写一遍。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from . import entities, interface_text, media_libraries, sample_images, settings_file

from .catalog_vocabulary import (CENSORED, EDITION_ORDER, FC2_BONUS_PREFIX, FC2_MAIN_PART, PERFORMER_TAG_PREFIX,
                                 PORTRAIT, current_length_band, current_orientation, current_tag, is_performer_marker)
from .coded_text import Said, coded
from .catalog_rules import (
    LENGTH_TAGS,
    canonical_tag_name,
    current_tags,
    fc2_collection_label,
    is_jav_asset,
    jav_edition_badges,
    jav_display_metadata,
    names_without_shared_part_tail,
    normalise_code_key,
    release_code_from_filename,
    part_marker,
    solo_performer_clause,
    tag_cat,
)
from .entities import normalize_entity_name, resolve_entity, upsert_asset_entity
from .catalog_versions import foldable_versions, label_text, partition_versions, version_label_parts
from .field_owners import parse_owners
from .metadata_policy import SOURCE_SPECS
from .media_sources import cost_for
from .regions import UNKNOWN_LABEL_CODE, infer_region, normalize_region, region_label, region_label_code
from .web_activity import DEFAULT_PROFILE_ID
from .web_state import WebContract
from .western_artwork import artwork_key
from .user_messages import UserValueError
from .table_filters import column_filters, range_limits


GROUP_TABLES = ('asset_catalog', 'asset_entity', 'entity')
CATALOG_ANY_FIELDS = ("q", "performer", "studio", "state", "translation_missing")


def _download_source_names(contract: WebContract) -> tuple[tuple[int, tuple[str, ...]], ...]:
    """入库资产对应的云下载种子名与网盘任务名，给版次判据当来源证据。

    一个资产绑过几次下载时取最后一次，文件是那一次落地的。整表读一次只要几毫秒，
    按 `download_task` 的代次缓存；下载在跑时每次轮询都会改这张表，所以结果做成可比较的
    元组，由分组快照当输入核对内容——只有绑定或名字真的变了，2 秒多的全库快照才重算。
    """
    def read():
        names: dict[int, tuple[str, ...]] = {}
        with contract.read_connection() as connection:
            for row in connection.execute(
                    "SELECT asset_id,display_name,remote_name FROM download_task "
                    "WHERE asset_id IS NOT NULL ORDER BY id DESC"):
                values = tuple(dict.fromkeys(
                    str(value).strip() for value in (row['display_name'], row['remote_name'])
                    if str(value or '').strip()))
                if values:
                    names.setdefault(int(row['asset_id']), values)
        return tuple(sorted(names.items()))
    return contract.cached_until_changed('catalog-download-source-names', read,
                                        tables=('download_task',))


def group_inputs(contract: WebContract) -> tuple:
    """分组快照在 `GROUP_TABLES` 之外的输入：版次还看种子名。

    缓存里用到 `video_work_key` 的计算也要带上它，否则下载绑定改了版次分组，
    按作品计的数不会跟着变。
    """
    return (_download_source_names(contract),)


def _group_cached(contract: WebContract, key: str, fn, *, allow_stale: bool = True):
    """分组快照及其派生缓存。"""
    return contract.cached_until_changed(
        key, fn, *group_inputs(contract), tables=GROUP_TABLES, allow_stale=allow_stale,
    )

#: 卡片随每条记录返回的女优上限。共演作品必须带上全部出镜者，而不是只留第一位；
#: 但 BEST 合集实测有 41 位，全量下发会把列表响应撑大，所以截断并同时给出总数，
#: 由界面显示「等 N 人」。详情页走 q_item，不受这个上限影响。
CARD_PERFORMERS = 6


def attach_artwork_fields(contract: WebContract, item: dict) -> None:
    """列表、详情与推荐共用本地官方封面和版本投影。"""
    from .strm import is_pointer
    from .media_identity import ownership
    item.update(ownership(settings_file.active(), item.get('path') or ''))
    if is_pointer(item.get('path') or item.get('name') or ''):
        item['size'] = None
        item['is_strm'] = True
    attach_cover_fields(contract, item)


def attach_cover_fields(contract: WebContract, item: dict) -> None:
    """本地封面、版本和取景投影，保留调用方的文件属性。"""
    key = artwork_key(item['id'], item.get('code'))
    item['has_cover'] = contract.has_cover(key)
    item['cover_key'] = key if item['has_cover'] else ''
    if item['has_cover']:
        item['cover_frame'] = contract.cover_frame(key)
        item['cover_version'] = contract.cover_version(key)
        item['poster_box'] = contract.poster_box(key)

# 旧扫描保存服务器本地时间，在线入库和新版扫描已经含时区。投影沿用写入格式来分辨这两类值。
_FIRST_SEEN_UTC = ("CASE WHEN a.first_seen GLOB '????-??-?? ??:??:??' "
                   "THEN strftime('%Y-%m-%dT%H:%M:%SZ',a.first_seen,'utc') ELSE a.first_seen END")
FIRST_SEEN_ORDER = f"julianday({_FIRST_SEEN_UTC})"

#: 排序拆成「列 + 方向」两段：`{d}` 由方向填入。方向不进列键，`时长` 才能在同一枚
#: 控件上翻转，而不是分裂成两个互斥选项，也不会有一个方向在界面上永远点不到。
#: 每个方向都显式 `NULLS LAST`——升序时 SQLite 默认把 NULL 排在最前，
#: 「时长最短」会先给出一整屏没有时长的条目。
SORT_COLUMNS = {
    "name": "a.name COLLATE NOCASE {d} NULLS LAST, a.id {d}",
    "new": FIRST_SEEN_ORDER + " {d} NULLS LAST, a.id {d}",
    "release": "a.release_date {d} NULLS LAST, " + FIRST_SEEN_ORDER + " {d} NULLS LAST, a.id {d}",
    "size": "a.size {d} NULLS LAST, a.id {d}",
    "dur": "a.duration {d} NULLS LAST, a.id {d}",
    "played": "a.last_played {d} NULLS LAST, a.id {d}",
    "rating": "a.rating {d} NULLS LAST, a.o_count {d} NULLS LAST, a.id {d}",
    "plays": "a.play_count {d} NULLS LAST, a.last_played {d} NULLS LAST, a.id {d}",
    "o": "a.o_count {d} NULLS LAST, a.id {d}",
}

#: 旧键沿用：地址栏和书签里存着把方向写进键名的值，认不出来它们会落到
#: `a.id DESC`——那不报错，只是给出一屏顺序看起来合理、其实没按要求排的结果。


def attach_jav_display_fields(row: dict, tags=(), entity_kinds=(), source_names=()) -> None:
    """Add one canonical display projection while retaining raw file identity fields."""
    # 产地取查询算好的那一列。取不到时退到番号推断——比直接读 `a.region` 强：那一列
    # 绝大多数行是空的，读它等于说「全都没判过」，韩国片又会原样回到 JAV 版式上。
    # 退化路径拿不到实体那一层，所以列表与详情的查询都把 `effective_region` 选出来。
    code = row.get('code') or _filename_fc2_code(row.get('name'))
    stored = normalize_region(row.get("region"))
    region = normalize_region(row.get("effective_region"))
    if not region:
        region = infer_region(code, row.get("name"))
    row["region"] = region
    row["region_label"] = region_label(region)
    row["region_label_code"] = region_label_code(region)
    # 详情页要能分开「这条是你定的」和「这是按番号猜的」，后者才需要请人确认。
    row["region_settled"] = bool(stored)
    row["is_jav"] = is_jav_asset(
        code, row.get("studio"), row.get("release_date"), entity_kinds,
        region,
    )
    if row["is_jav"]:
        row.update(jav_display_metadata(row.get("name"), code, tags, source_names))


@lru_cache(maxsize=65536)
def _filename_fc2_code(name) -> str:
    # 分组快照每次重算都要对全部文件名解析一遍；只看文件名，按它记住。
    code = release_code_from_filename(name) or ''
    return code if code.startswith('FC2-PPV-') else ''


def tag_is_not_a_performer_name(tag: str) -> str:
    """「这个标签不是某个女优的名字」的 SQL 判据。

    同名的标签和 performer 身份会互相冒充，所以标签榜要把它们排掉。这条同样写了
    四份，其中一份拿 `lower(trim(t.tag))` 去比 `performer.normalized_name`——后者
    是 Python casefold 写进去的，而 SQLite 的 lower() 只认 ASCII，于是西里尔或
    带罗马数字的名字永远排不掉。列一侧一律走 `peach_normalize()`。
    """
    return ("NOT EXISTS(SELECT 1 FROM entity performer WHERE performer.kind='performer' "
            f"AND performer.normalized_name={tag})")


def tag_hidden_on_asset(asset: str, tag: str) -> str:
    """默认档案是否单独隐藏了这部作品上的标签。"""
    return ("EXISTS(SELECT 1 FROM asset_tag_preference p "
            f"WHERE p.asset_id={asset} AND p.profile_id='{DEFAULT_PROFILE_ID}' "
            f"AND p.hidden=1 AND p.normalized_tag={tag})")


def tag_not_hidden(asset: str, tag: str) -> str:
    """「这个标签没有被用户隐藏」的 SQL 判据。

    同一条规则此前在五处各写了一份裸 SQL。join 列和比较列因查询语境不同是正常的，
    但规则本体（默认档案、hidden=1、按归一化名比对）只该有一份：漏抄一处，被隐藏
    的标签就会从那个表面漏回来，而这属于语义契约。

    `tag` 传比较用的表达式。列一侧要用 `peach_normalize()`——SQLite 的 lower() 只认
    ASCII，拿它去比 Python casefold 写进去的值，非 ASCII 标签永远匹配不上。
    """
    return (f"NOT EXISTS(SELECT 1 FROM (SELECT {tag} AS name) tag_visibility WHERE "
            + tag_hidden_on_asset(asset, "tag_visibility.name") + " OR "
            "EXISTS(SELECT 1 FROM entity hidden_tag WHERE json_extract(hidden_tag.metadata_json,'$.user_tag_hidden')=1 "
            "AND hidden_tag.id IN (SELECT id FROM entity WHERE kind='tag' AND normalized_name=tag_visibility.name "
            "UNION SELECT al.entity_id FROM entity_alias al JOIN entity owner ON owner.id=al.entity_id "
            "WHERE owner.kind='tag' AND al.normalized_alias=tag_visibility.name)))")


_HIDDEN_TAG_STATE_LOCK = threading.Lock()
_HIDDEN_TAG_STATE_CACHE: OrderedDict[tuple, tuple[tuple[str, ...], bool]] = OrderedDict()
_HIDDEN_TAG_STATE_MAX = 32
_HIDDEN_TAG_TABLES = ("entity", "entity_alias", "asset_tag_preference")


def _hidden_tag_state(connection) -> tuple[tuple[str, ...], bool] | None:
    """读取并按修订号缓存「全局隐藏标签归一化名集合」和「是否存在单作品隐藏偏好」。"""
    cache_key = entities.ledger_revision_key(connection, _HIDDEN_TAG_TABLES)
    if cache_key is not None:
        with _HIDDEN_TAG_STATE_LOCK:
            cached = _HIDDEN_TAG_STATE_CACHE.get(cache_key)
            if cached is not None:
                _HIDDEN_TAG_STATE_CACHE.move_to_end(cache_key)
                return cached
    try:
        hidden_names = tuple(sorted({
            str(row[0]) for row in connection.execute(
                "SELECT e.normalized_name FROM entity e "
                "WHERE e.kind='tag' AND json_extract(e.metadata_json,'$.user_tag_hidden')=1 "
                "AND e.normalized_name IS NOT NULL "
                "UNION "
                "SELECT al.normalized_alias FROM entity_alias al "
                "JOIN entity e ON e.id=al.entity_id "
                "WHERE e.kind='tag' AND json_extract(e.metadata_json,'$.user_tag_hidden')=1 "
                "AND al.normalized_alias IS NOT NULL"
            )
        }))
        has_asset_hidden = bool(connection.execute(
            f"SELECT 1 FROM asset_tag_preference WHERE profile_id='{DEFAULT_PROFILE_ID}' "
            "AND hidden=1 LIMIT 1"
        ).fetchone())
    except sqlite3.OperationalError:
        return None
    state = (hidden_names, has_asset_hidden)
    if cache_key is not None:
        with _HIDDEN_TAG_STATE_LOCK:
            _HIDDEN_TAG_STATE_CACHE[cache_key] = state
            _HIDDEN_TAG_STATE_CACHE.move_to_end(cache_key)
            while len(_HIDDEN_TAG_STATE_CACHE) > _HIDDEN_TAG_STATE_MAX:
                _HIDDEN_TAG_STATE_CACHE.popitem(last=False)
    return state


def tag_not_hidden_sql(
    connection, asset: str, tag: str, *, param_prefix: str | None = None
) -> tuple[str, list | dict]:
    """与 `tag_not_hidden` 语义等价的快速 SQL 判据：消除每行一次的五表 UNION 相关子查询。

    没有任何全局隐藏或单作品隐藏时直接退化为常量 `1`；存在全局隐藏时改用预取集合的
    `NOT IN`（按修订号缓存），存在单作品隐藏时才保留主键定位的 `asset_tag_preference` 检查。
    """
    empty: list | dict = {} if param_prefix is not None else []
    state = _hidden_tag_state(connection)
    if state is None:
        return tag_not_hidden(asset, tag), empty
    hidden_names, has_asset_hidden = state
    clauses: list[str] = []
    params_list: list[str] = []
    params_dict: dict[str, str] = {}
    if has_asset_hidden and asset.strip().upper() != "NULL":
        clauses.append("NOT " + tag_hidden_on_asset(asset, tag))
    if hidden_names:
        if param_prefix is not None:
            placeholders = []
            for idx, name in enumerate(hidden_names):
                key = f"{param_prefix}{idx}"
                placeholders.append(f":{key}")
                params_dict[key] = name
            marks = ",".join(placeholders)
        else:
            marks = ",".join("?" for _ in hidden_names)
            params_list.extend(hidden_names)
        if "" in hidden_names:
            clauses.append(f"({tag} IS NULL OR {tag} NOT IN ({marks}))")
        else:
            clauses.append(f"COALESCE({tag},'') NOT IN ({marks})")
    if not clauses:
        return "1", empty
    clause = clauses[0] if len(clauses) == 1 else "(" + " AND ".join(clauses) + ")"
    return clause, (params_dict if param_prefix is not None else params_list)


#: 「未归属」是一个真实的集合，不是详情页上的一句说明文字：22509 部视频里 4566 部
#: 没有任何署名人。判据和卡片署名同源（`cardIdentity` 取 creator 或 performer），
#: 所以卡片上写着「未归属」的每一条，点进这个集合都必须在里面。厂牌和系列不算归属：
#: 「ラグジュTV 出品」不回答「这是谁」，把有厂牌的排除掉会让集合小掉 631 条，而那批
#: 恰恰是最该被找出来补人的。
UNOWNED_ASSET_CLAUSE = (
    "NOT EXISTS(SELECT 1 FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
    "WHERE ae.asset_id=a.id AND e.kind IN ('performer','creator')) "
    "AND COALESCE(trim(a.creator),'')=''"
)

#: 搜索里的同一条关系，但按名字模糊比，并且认别名——事务所改名比女优改艺名还常见，
#: 「GRANZPRO」和「LiStarPRO」是同一批人。
AGENCY_SEARCH_CLAUSE = (
    "EXISTS(SELECT 1 FROM asset_entity ae "
    "JOIN entity_membership m ON m.member_id=ae.entity_id "
    "JOIN entity agency ON agency.id=m.agency_id "
    "WHERE ae.asset_id=a.id AND agency.kind='agency' "
    "AND (agency.canonical_name LIKE ? OR EXISTS(SELECT 1 FROM entity_alias al "
    "WHERE al.entity_id=agency.id AND al.alias LIKE ?)))"
)


#: 普通馆藏展示在库正片，排除附属媒体、回收站和标「已消失」的资源。
#: （`disposal` 为空，ADR-0087）。列表、搜索和补全
#: 共用这一份。各写各的后果是补全会补出回收站里的作品——那一条点开是已经删掉的片，
#: 而列表本身从来不显示它，所以只会在补全这一个表面上露出来。
VISIBLE_CATALOG_ASSET = (
    "a.medium='video' AND a.disposal IS NULL AND NOT peach_is_local_extra(a.name,a.path)"
)


def region_filter(value, trash: bool) -> tuple[list[str], list[str]]:
    """产地筛选的条件与参数；回收站和空参数都返回空。

    产地和时长、画幅一样是内容条件，回收站不带。`none` 是「还没判过产地」那一批，
    它得能筛出来：判产地是件要人一条条过的活，没有这个入口就看不到还剩多少。
    """
    if trash or not value:
        return [], []
    picked = sorted({
        "" if item.strip().lower() == "none" else normalize_region(item)
        for item in str(value).split(",") if item.strip()
    })
    if not picked:
        return [], []
    return [f"{EFFECTIVE_REGION_SQL} IN ({','.join('?' * len(picked))})"], picked


def region_facet_rows(rows) -> list[dict]:
    """产地筛选项，连未判定那一档一起给。

    判产地是人一条条过的活，看不见还剩多少就没人会去过。未判定在筛选参数里写作
    `none`，空串到不了查询串里。`label` 是 zh-CN 原文，前端按 `label_code` 取当前语言。
    """
    out = []
    for row in rows:
        code = region_label_code(row["k"]) or UNKNOWN_LABEL_CODE
        out.append({**dict(row), "k": row["k"] or "none",
                    "label": interface_text.text(f"server:{code}"), "label_code": code})
    return out


def _entity_asset_filter(connection, kind: str, name: str) -> tuple[str, list]:
    """名称按资料页身份解析，作品范围包含旗下厂牌或事务所成员。"""
    from .web_entity import _tag_scope_visibility_sql, scope_predicate

    entity = resolve_entity(connection, kind, name)
    if entity is None:
        return "0", []
    vis_clause, vis_params = _tag_scope_visibility_sql(connection, kind, "scoped.entity_id", "scoped.asset_id")
    predicate = scope_predicate(kind, "scoped.entity_id") + vis_clause
    return f"a.id IN (SELECT scoped.asset_id FROM asset_entity scoped WHERE {predicate})", [entity["id"], *vis_params]


def _canonical_tag_names(contract, names):
    """筛选使用当前规范名，重复别名只生成一份条件。"""
    with contract.read_connection() as connection:
        canonical = []
        for name in names:
            tag_id = entities._ingest_name_id(connection, 'tag', canonical_tag_name(name))
            canonical.append(connection.execute('SELECT canonical_name FROM entity WHERE id=?', (tag_id,)).fetchone()[0]
                             if tag_id is not None else canonical_tag_name(name))
        return list(dict.fromkeys(canonical))


RELEASE_YEAR_SQL = ("CASE WHEN substr(trim(a.release_date),1,4) GLOB '[0-9][0-9][0-9][0-9]' "
                    "AND substr(trim(a.release_date),1,4) BETWEEN '1000' AND '9999' "
                    "AND (length(trim(a.release_date))=4 OR substr(trim(a.release_date),5,1)='-') "
                    "THEN substr(trim(a.release_date),1,4) ELSE '' END")


def release_year_filter(value, *, trash=False):
    if not value or trash:
        return [], []
    years = sorted(set(str(value).split(',')))
    if any(year != 'none' and (not re.fullmatch(r'[1-9][0-9]{3}', year)) for year in years):
        raise UserValueError('api.catalog.invalidReleaseYear')
    return [RELEASE_YEAR_SQL + ' IN (' + ','.join('?' for _ in years) + ')'], [
        '' if year == 'none' else year for year in years]


def column_page(args):
    """列选项每次只取一页，搜索词与目录搜索独立。"""
    return (str(args.get('column_q') or '').strip(), max(0, int(args.get('column_offset') or 0)),
            max(1, min(int(args.get('column_limit') or 24), 100)))


def column_search(query):
    """列选项复用搜索补全的规范名、别名和检索词判据。"""
    if not query:
        return '', []
    from .web_entity import SUGGEST_ENTITY_MATCH, _suggest_patterns
    patterns = _suggest_patterns(query)
    parameters = [patterns[name] for name in re.findall(r':(\w+)', SUGGEST_ENTITY_MATCH)]
    return re.sub(r':\w+', '?', SUGGEST_ENTITY_MATCH), parameters


SCALAR_COLUMN_EXPRESSIONS = {
    "rating": "CAST(CAST(round(min(max(COALESCE(a.rating,0),0),100)/20.0) AS INTEGER) AS TEXT)",
    "resolution": "CASE WHEN a.width>0 AND a.height>0 THEN CAST(a.width AS TEXT)||'x'||CAST(a.height AS TEXT) ELSE 'none' END",
}

CATALOG_RANGE_COLUMNS = {
    "size": ("number", "a.size"),
    "dur": ("number", "CASE WHEN a.duration>0 THEN a.duration END"),
    "plays": ("number", "COALESCE(a.play_count,0)"),
    "o": ("number", "COALESCE(a.o_count,0)"),
    "new": ("timestamp", f"unixepoch({_FIRST_SEEN_UTC})"),
    "played": ("timestamp", "NULLIF(CAST(a.last_played AS REAL),0)"),
    "release": ("date", "date(a.release_date)"),
}
CATALOG_RANGE_KINDS = {key: kind for key, (kind, _) in CATALOG_RANGE_COLUMNS.items()}
CATALOG_DATE_COLUMNS = {key for key, kind in CATALOG_RANGE_KINDS.items() if kind != "number"}


def _column_filter_predicate(contract, selected):
    conditions, parameters = [], []
    with contract.read_connection() as connection:
        for column, selection in selected.items():
            if column in CATALOG_RANGE_COLUMNS:
                kind, expression = CATALOG_RANGE_COLUMNS[column]
                for operator, bound in range_limits(selection["range"], kind):
                    conditions.append(f"{expression} {operator} ?")
                    parameters.append(bound)
                continue
            exclude = isinstance(selection, dict)
            values = selection['exclude'] if exclude else selection
            choices = []
            for value in values:
                if column == 'library':
                    clause, params = media_libraries.predicate(settings_file.active(), value)
                elif column in SCALAR_COLUMN_EXPRESSIONS:
                    clause, params = SCALAR_COLUMN_EXPRESSIONS[column] + '=?', [value]
                elif column == 'people' and value == 'owner:none':
                    clause, params = UNOWNED_ASSET_CLAUSE, []
                else:
                    kind, name = value.split(':', 1) if column == 'people' else ('tag', value)
                    clause, params = _entity_asset_filter(connection, kind, name)
                choices.append(clause)
                parameters.extend(params)
            combined = '(' + ' OR '.join(choices) + ')' if choices else '0'
            conditions.append('NOT ' + combined if exclude else combined)
    return conditions, parameters


def _catalog_entity_filters(contract, args):
    """实体筛选与详情页根范围分别解析，多个关系共同约束作品。"""
    subjects = [(kind, names) for kind in ("creator", "performer", "studio", "series", "agency")
                if (names := _catalog_filter_values(args, kind))]
    scope_kind, scope_name = args.get("scope_kind", ""), args.get("scope_name", "")
    if scope_kind or scope_name:
        if scope_kind not in {"creator", "performer", "studio", "series", "agency", "tag"} or not scope_name:
            raise ValueError("invalid catalog scope")
        subjects.append((scope_kind, [scope_name]))
    if not subjects:
        return [], []
    where, parameters = [], []
    with contract.read_connection() as connection:
        for kind, names in subjects:
            choices = []
            for name in names:
                clause, values = _entity_asset_filter(connection, kind, name)
                choices.append(clause)
                parameters.extend(values)
            where.append(_any_catalog_match(choices))
    return where, parameters


def _catalog_filter_values(args, key):
    if key in CATALOG_ANY_FIELDS and (raw := args.get(key + "_any")):
        values = list(dict.fromkeys(part.strip() for part in re.split(r"[,，]", raw) if part.strip()))
        if not values or len(values) > 50 or any(len(value) > 100 for value in values):
            raise UserValueError("api.catalog.invalidColumnFilters")
        return values
    return [args[key]] if args.get(key) else []


def _any_catalog_match(choices):
    return choices[0] if len(choices) == 1 else "(" + " OR ".join(choices) + ")"


def _translation_filter(languages, trash):
    languages = [language for language in languages if language in ("zh-TW", "zh-CN", "en")]
    if trash or not languages:
        return [], []
    return [
        "a.medium='video'",
        _any_catalog_match([
            "NOT EXISTS (SELECT 1 FROM asset_content_translation tr WHERE tr.asset_id=a.id AND tr.language=?)"
        ] * len(languages)),
    ], languages


def catalog_root_predicate(contract):
    config = settings_file.active()
    # 独立账本（例如 serve --db）沿用自身范围，避免套用默认账本的媒体根目录。
    if contract.db_path.absolute() != (config.directory('database') / 'ledger.db').absolute():
        return "1", []
    return media_libraries.catalog_predicate(config)


def _catalog_storage_filters(contract, args, *, trash):
    from .web_folders import folder_filter

    where, parameters = folder_filter(contract, args)
    if location_filter := args.get("loc"):
        locations = [item for item in location_filter.split(",") if item]
        where.append("a.location IN (%s)" % ",".join("?" * len(locations)))
        parameters.extend(locations)
    if library := args.get("library"):
        clause, values = media_libraries.predicate(settings_file.active(), library)
        where.append(clause)
        parameters.extend(values)
    elif not trash:
        clause, values = catalog_root_predicate(contract)
        where.append(clause)
        parameters.extend(values)
    return where, parameters


def _has_fts_dirty(contract: WebContract) -> bool:
    """检查是否存在进程外工具遗留的未刷新 `fts_dirty` 行（纯只读，<0.005ms）。"""
    with contract.read_connection() as connection:
        try:
            return connection.execute("SELECT 1 FROM fts_dirty LIMIT 1").fetchone() is not None
        except sqlite3.OperationalError:
            return False


def _catalog_keyword_filter(contract, query):
    where, par = [], []
    if len(query) >= 3 and contract.has_fts():
        # 事务所名不在 FTS 索引里，也不该进去：`asset_search` 索引的是作品自己的
        # 文字和它名下的实体名，而事务所隔着一层成员关系。搜「Capsule Agency」
        # 要能出这家人的片，所以在这里并联一条成员关系的判据。
        # 写成单一 `a.id IN (FTS UNION 事务所成员)` 而非 `OR EXISTS(...)`：
        # `OR` 会让 SQLite 放弃 FTS5 索引转而全表扫描 `asset`，`UNION` 则让两侧
        # 各自走索引收齐候选 id 再按主键回查 `asset`。
        dirty_branch = ""
        dirty_params: list = []
        if _has_fts_dirty(contract):
            pattern = f"%{query}%"
            dirty_branch = (
                " UNION "
                "SELECT d.asset_id FROM fts_dirty d JOIN asset da ON da.id=d.asset_id "
                "WHERE da.name LIKE ? OR da.catalog_title LIKE ? "
                "OR da.original_title LIKE ? OR da.code LIKE ? "
                "OR EXISTS(SELECT 1 FROM asset_entity dae JOIN entity de ON de.id=dae.entity_id "
                "WHERE dae.asset_id=d.asset_id AND (de.canonical_name LIKE ? "
                "OR EXISTS(SELECT 1 FROM entity_alias dal WHERE dal.entity_id=de.id AND dal.alias LIKE ?) "
                "OR EXISTS(SELECT 1 FROM entity_search_term dst WHERE dst.entity_id=de.id AND dst.term LIKE ?)))"
            )
            dirty_params = [pattern] * 7
        where.append(
            "a.id IN ("
            "SELECT asset_id FROM asset_search WHERE asset_search MATCH ? "
            "UNION "
            "SELECT ae.asset_id FROM entity agency "
            "JOIN entity_membership m ON m.agency_id=agency.id "
            "JOIN asset_entity ae ON ae.entity_id=m.member_id "
            "WHERE agency.kind='agency' "
            "AND (agency.canonical_name LIKE ? OR EXISTS(SELECT 1 FROM entity_alias al "
            "WHERE al.entity_id=agency.id AND al.alias LIKE ?))"
            + dirty_branch + ")"
        )
        par.append('"' + query.replace('"', '""') + '"')
        par += [f"%{query}%"] * 2
        par.extend(dirty_params)
    else:
        # 短查询走 LIKE，必须和 FTS 覆盖同样的身份写法：规范名、别名和检索词。
        # 反转为 `a.id IN (资产直匹配 UNION 匹配实体->asset_entity UNION 匹配事务所->成员->asset_entity)`，
        # 避免 `OR EXISTS(...)` 在 5 万视频上对每条视频做 4 层相关子查询；2 字查询优先用侧库二元组收窄候选。
        pattern = f"%{query}%"
        cand_prefix = ""
        cand_params: list = []
        if len(query) >= 2:
            from .query_index import query_index_for
            short_hits = query_index_for(contract).search_short_candidates(contract, query)
            if short_hits is not None:
                matched_assets, _ = short_hits
                if not matched_assets:
                    return "0", []
                if len(matched_assets) <= 2000:
                    sorted_ids = sorted(matched_assets)
                    cand_prefix = f"a.id IN ({','.join('?' * len(sorted_ids))}) AND "
                    cand_params = sorted_ids
        entity_match_sql = (
            "SELECT id FROM entity WHERE kind IN ('creator','performer','studio','series','tag') "
            "AND canonical_name LIKE ? "
            "UNION SELECT al.entity_id FROM entity_alias al JOIN entity e ON e.id=al.entity_id "
            "WHERE e.kind IN ('creator','performer','studio','series','tag') AND al.alias LIKE ? "
            "UNION SELECT st.entity_id FROM entity_search_term st JOIN entity e ON e.id=st.entity_id "
            "WHERE e.kind IN ('creator','performer','studio','series','tag') AND st.term LIKE ?"
        )
        agency_match_sql = (
            "SELECT id FROM entity WHERE kind='agency' AND canonical_name LIKE ? "
            "UNION SELECT al.entity_id FROM entity_alias al JOIN entity e ON e.id=al.entity_id "
            "WHERE e.kind='agency' AND al.alias LIKE ?"
        )
        where.append(
            cand_prefix
            + "a.id IN ("
            "SELECT id FROM asset WHERE name LIKE ? OR catalog_title LIKE ? "
            "OR original_title LIKE ? OR code LIKE ? "
            f"UNION SELECT ae.asset_id FROM asset_entity ae WHERE ae.entity_id IN ({entity_match_sql}) "
            "UNION SELECT ae.asset_id FROM entity_membership m "
            "JOIN asset_entity ae ON ae.entity_id=m.member_id "
            f"WHERE m.agency_id IN ({agency_match_sql}))"
        )
        par.extend(cand_params)
        par += [pattern] * 9
    return where[0], par


def _catalog_tag_filter(contract, args):
    where, par = [], []
    if args.get("tag"):
        # 旧书签里的出演者标记还是旧前缀，先换成现在的写法（ADR-0162）。
        tags = [current_tag(x) for x in args["tag"].split(",") if x]
        tags = _canonical_tag_names(contract, tags)
        with contract.read_connection() as connection:
            state = _hidden_tag_state(connection)
        clauses: list[str] = []
        clause_params: list = []
        for tag in tags:
            normalized = normalize_entity_name(tag)
            if state is not None:
                hidden_names, has_asset_hidden = state
                if normalized in hidden_names:
                    clauses.append("0")
                    continue
                extra = (" AND NOT " + tag_hidden_on_asset("a.id", "?")) if has_asset_hidden else ""
                clauses.append(
                    "(a.id IN (SELECT ae.asset_id FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
                    "WHERE e.kind='tag' AND e.canonical_name=? UNION "
                    f"SELECT t.asset_id FROM asset_tag t WHERE t.tag=?){extra})"
                )
                clause_params.extend((tag, tag, *((normalized,) if has_asset_hidden else ())))
            else:
                clauses.append(
                    "(a.id IN (SELECT ae.asset_id FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
                    "WHERE e.kind='tag' AND e.canonical_name=? UNION "
                    "SELECT t.asset_id FROM asset_tag t WHERE t.tag=?) AND "
                    + tag_not_hidden("a.id", "?") + ")"
                )
                clause_params.extend((tag, tag, normalized))
        if args.get("tag_match") == "any" and len(clauses) > 1:
            where.append("(" + " OR ".join(clauses) + ")")
            par.extend(clause_params)
        else:
            # 默认保持原有组合语义：逗号分隔的标签必须全部满足。
            where.extend(clauses)
            par.extend(clause_params)
    return where, par


def catalog_filter(contract: WebContract, args):
    """视频列表与侧栏使用同一组筛选条件。"""
    trash = args.get("state") == "trash"
    # 普通馆藏仍是视频表面；回收站必须展示所有文件类型，否则从垃圾复核移入的
    # 图片、网址快捷方式等会变成不可见、不可恢复，只能被「清空回收站」直接删掉。
    where, par = ([] if trash else [VISIBLE_CATALOG_ASSET]), []
    columns = column_filters(args.get('column_filters'), {'people', 'library', 'tags', *SCALAR_COLUMN_EXPRESSIONS},
                             CATALOG_RANGE_KINDS)
    if columns:
        conditions, parameters = _column_filter_predicate(contract, columns)
        where.extend(conditions)
        par.extend(parameters)
    storage_where, storage_parameters = _catalog_storage_filters(contract, args, trash=trash)
    where.extend(storage_where)
    par.extend(storage_parameters)
    if trash:
        where.append("a.disposal='trash'")
    entity_where, entity_parameters = _catalog_entity_filters(contract, args)
    where.extend(entity_where)
    par.extend(entity_parameters)
    # 没有署名人的那批也是一类，和「某某的作品」并列，不是一句写在详情页上的说明。
    if args.get("owner") == "none":
        where.append(UNOWNED_ASSET_CLAUSE)
    tag_where, tag_par = _catalog_tag_filter(contract, args)
    where.extend(tag_where)
    par.extend(tag_par)
    # 回收站是跨类型恢复入口。首页遗留的「只看有缩略图」、时长、画幅和 JAV
    # 条件只对视频成立，带进这里会再次把图片、网址快捷方式等资源藏起来。
    if not trash and args.get("len"):
        where.append("a.ctx_length = ?"); par.append(current_length_band(args["len"]))
    if not trash and args.get("dur_min"):
        where.append("a.duration >= ?"); par.append(max(0, float(args["dur_min"])))
    if not trash and args.get("dur_max"):
        where.append("a.duration <= ?"); par.append(max(0, float(args["dur_max"])))
    if not trash and args.get("orient"):
        # 旧书签与历史地址里的 `orient=竖屏` 长期照认（ADR-0162）。
        where.append("a.ctx_orient = ?"); par.append(current_orientation(args["orient"]))
    elif not trash and args.get("exclude_vertical") == "1":
        where.append("(a.ctx_orient IS NULL OR a.ctx_orient <> ?)"); par.append(PORTRAIT)
    region_where, region_par = region_filter(args.get("region"), trash)
    where += region_where
    par += region_par
    year_where, year_par = release_year_filter(args.get('year'), trash=trash)
    where += year_where
    par += year_par
    if not trash and args.get("jav") == "1":
        # 只有番号形态还不够：JI-103 这类 creator clip 没有任何发行证据。
        where.append(JAV_ASSET_PREDICATE)
    translation_where, translation_par = _translation_filter(_catalog_filter_values(args, "translation_missing"), trash)
    where += translation_where
    par += translation_par
    table_query = (args.get("table_q") or "").strip()
    if table_query:
        condition, values = _catalog_keyword_filter(contract, table_query)
        where.append(condition)
        par.extend(values)
    queries = _catalog_filter_values(args, "q")
    if queries:
        terms = [_catalog_keyword_filter(contract, query.strip()) for query in queries]
        where.append(_any_catalog_match([clause for clause, _ in terms]))
        for _, parameters in terms:
            par.extend(parameters)
    states = [predicate for value in _catalog_filter_values(args, "state") if (predicate := state_predicate(value))]
    if states:
        where.append(_any_catalog_match(states))
    if not trash and args.get("thumb") == "1":
        # 已保存的关注条目只登记在线资产，不下载媒体或生成本地缩略图。
        # 它仍然是可筛选的真实资产；若沿用首页的缩略图门槛，来源 facet 会显示
        # 「在线 1」，点进去却永远是 0 条。
        where.append("(a.snapshot_path IS NOT NULL OR a.location = 'online')")

    return where, par


def orientation_member(args) -> Callable[[dict], bool] | None:
    """列表按画幅筛时，分卷、版本组里哪些成员算进这张卡。

    条件与 `catalog_filter` 的画幅那两条逐字对应：显式 `orient` 只算同画幅，首页主网格的
    `exclude_vertical` 只算非竖屏（未测出画幅的也算）。回收站不按画幅筛，也不收窄。
    不按画幅筛时返回 None，组照整部作品算。
    """
    if args.get("state") == "trash":
        return None
    if args.get("orient"):
        orient = current_orientation(args["orient"])
        return lambda member: member.get("ctx_orient") == orient
    if args.get("exclude_vertical") == "1":
        return lambda member: member.get("ctx_orient") != PORTRAIT
    return None


def seeded_order(seed) -> str:
    """按种子打散的 ORDER BY 片段，列名固定是 `a.id`。

    同一粒种子顺序固定，翻页不重不漏；换一粒就是「换一批」。拼进 SQL 的是算出来的
    整数，不是请求里的原文。"""
    sd = int(seed or 1) % 99991 or 7
    return f"((a.id * {sd}) % 99991), a.id"


CATALOG_TOTAL_TABLES = GROUP_TABLES + (
    'asset_tag', 'asset_tag_preference', 'asset_preference', 'watch_queue',
    'entity_classification', 'entity_external_ref', 'entity_identity_link', 'profile',
)


def _compute_catalog_totals(
    contract: WebContract, where, parameters, args, *, playback_queue: bool = False, assignment: bool = False,
):
    from .query_index import query_index_for
    qidx = query_index_for(contract)
    projected = qidx.query_catalog_totals(
        contract, args, playback_queue=playback_queue, assignment=assignment,
    )
    if projected is not None:
        return projected
    with contract.read_connection() as connection:
        return tuple(connection.execute(
            "SELECT count(*),COALESCE(sum(a.size),0),count(DISTINCT "
            + video_work_key(contract, connection) + ") FROM asset a WHERE "
            + " AND ".join(where), parameters).fetchone())


def _catalog_totals(
    contract: WebContract, where, parameters, args, *, playback_queue: bool = False, assignment: bool = False,
):
    """同一集合的总数、体积与作品数不随排序、种子和分页改变。"""
    def read():
        return _compute_catalog_totals(
            contract, where, parameters, args, playback_queue=playback_queue, assignment=assignment,
        )
    common = {'sort', 'seed', 'dir', 'limit', 'offset', 'count', 'state', 'jav',
              'loc', 'len', 'orient', 'region', 'exclude_vertical', 'thumb', 'library', 'year', 'summary_only'}
    if any(value and key not in common for key, value in args.items()):
        return read()
    return contract.cached_until_changed(
        repr(('catalog-totals', tuple(where), tuple(parameters))), read,
        tuple(contract.database.media_roots), *group_inputs(contract),
        tables=CATALOG_TOTAL_TABLES + (('asset',) if args.get('state') in {'fresh', 'played'} else ()),
        allow_stale=False)


def _catalog_order(args):
    """排序列、固定种子与每日轮换共用确定的目录顺序。"""
    sort_key = str(args.get("sort") or "")
    direction = "ASC" if str(args.get("dir") or "").lower() == "asc" else "DESC"
    column = SORT_COLUMNS.get(sort_key)
    order = column.format(d=direction) if column else ("RANDOM()" if sort_key == "rand" else None)
    if order is None:
        if args.get("sort") == "seed":
            order = seeded_order(args.get("seed"))
        elif args.get("sort") == "daily" or not args.get("sort"):
            # 每日轮换：用当天日期做种子打散，同一天顺序固定，隔天自动换一批。
            # 不用 RANDOM() —— 那样每次刷新都不同，翻页还会重复/漏掉。
            seed = int(time.strftime("%Y%m%d")) % 9973 or 7
            order = f"((a.id * {seed}) % 99991), a.id"
        else:
            order = "a.id DESC"
    return order


def q_items(contract: WebContract, args, *, playback_queue=False, assignment=False):
    from .query_index import query_index_for

    where, par = catalog_filter(contract, args)
    if playback_queue or assignment:
        where.append("a.medium='video' AND a.disposal IS NULL AND a.location<>'online'")
    if args.get('summary_only') == '1':
        count, size, works = _catalog_totals(
            contract, where, par, args, playback_queue=playback_queue, assignment=assignment,
        )
        return {'total': count, 'bytes': size, 'work_total': works}
    order = _catalog_order(args)
    lim = max(1, min(int(args.get("limit", 60)), 200))
    off = max(0, int(args.get("offset", 0)))
    include_total = args.get("count", "1") != "0"
    fetch_limit = lim if include_total else lim + 1
    where_sql = " AND ".join(where)

    # 优先通过本地侧库投影索引取当前页 id（零全表扫、零逐行 Python UDF 跨界），
    # 再按主键在 ledger.db 批量补齐 <=limit 条展示列。
    projected_page = query_index_for(contract).query_catalog_page(
        contract, args, lim=lim, off=off, include_total=False,
        playback_queue=playback_queue, assignment=assignment,
    )
    with contract.read_connection() as c:
        if projected_page is not None:
            page_ids, has_more, _ = projected_page
        else:
            id_rows = c.execute(
                f"SELECT a.id FROM asset a WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
                [*par, fetch_limit, off],
            ).fetchall()
            has_more = len(id_rows) > lim if not include_total else None
            page_ids = [int(row[0]) for row in id_rows[:lim]]
        if page_ids:
            marks = ",".join("?" for _ in page_ids)
            by_id = {
                int(row["id"]): dict(row)
                for row in c.execute(
                    CATALOG_LIST_SELECT + f"FROM asset a WHERE a.id IN ({marks})",
                    page_ids,
                )
            }
            rows = [by_id[asset_id] for asset_id in page_ids if asset_id in by_id]
        else:
            rows = []
        # 条数和体积同一次聚合出来：回收站卡片要说的是「清空能腾出多少」，
        # 为它单独再发一次请求只是把同一条 WHERE 又跑一遍。
        cnt, total_bytes, work_total = (
            _catalog_totals(
                contract, where, par, args, playback_queue=playback_queue, assignment=assignment,
            ) if include_total else (None, None, None))
    attach_catalog_list_fields(contract, rows, assignment=assignment)
    shown = orientation_member(args)
    attach_multipart_groups(contract, rows, shown)
    attach_edition_groups(contract, rows, shown)
    return {"total": cnt, "work_total": work_total, "bytes": total_bytes, "items": rows, "has_more": has_more}

def _has_local_poster(contract: WebContract, asset_id) -> bool:
    check = getattr(contract, "has_local_poster", None)
    if check is not None:
        return bool(check(asset_id))
    return (contract.poster_root / f"{asset_id}_4.jpg").is_file()


def attach_catalog_list_fields(contract: WebContract, rows: list[dict], *, assignment=False) -> None:
    """首页、统计等清单共用逐文件的封面、归属和人员投影。"""
    if not rows:
        return
    attach_catalog_card_identity(contract, rows)
    sources = dict(_download_source_names(contract))
    for r in rows:
        r["cost"] = cost_for(r['location'], r.get('path'))
        r["has_thumb"] = contract.has_snapshot(r["snapshot_path"])
        r['has_local_poster'] = _has_local_poster(contract, r['id'])
        attach_artwork_fields(contract, r)
        # 卡片上的出镜者称谓、规范番号、版本徽章与详情页使用同一份投影。
        attach_jav_display_fields(r, r.get("tags", ()), r.pop("_entity_kinds", ()),
                                  sources.get(r["id"], ()))
        r.pop("snapshot_path", None)
        path = r.pop("path", None)
        if assignment and path:
            r["file_path"] = path
    attach_saved_follow_cards(contract, rows)


def attach_catalog_card_identity(contract: WebContract, rows: list[dict]) -> None:
    """批量投影馆藏卡片的署名和经过隐藏规则筛选的摘要标签。"""
    if rows:
        ids = [r["id"] for r in rows]
        qm = ",".join("?" * len(ids))
        tmap: dict[int, list[str]] = {}
        for aid, tag in con_tags(contract, ids, qm):
            tmap.setdefault(aid, []).append(tag)
        emap: dict[int, dict[str, list[str]]] = {}
        performer_refs: dict[int, list[dict[str, object]]] = {}
        creator_refs: dict[int, dict[str, object]] = {}
        for aid, entity_id, kind, name in con_entities(contract, ids, qm):
            emap.setdefault(aid, {}).setdefault(kind, []).append(name)
            if kind == "performer":
                performer_refs.setdefault(aid, []).append(
                    entity_ref(contract, "performer", entity_id, name))
            elif kind == "creator" and aid not in creator_refs:
                creator_refs[aid] = entity_ref(contract, kind, entity_id, name)
        attach_creator_reference_details(contract, creator_refs.values())
        for r in rows:
            ts = tmap.get(r["id"], [])
            canonical = emap.get(r["id"], {})
            canonical_tags = canonical.get("tag", [])
            canonical_performers = canonical.get("performer", [])
            all_performers = canonical_performers or [
                tag.removeprefix(PERFORMER_TAG_PREFIX) for tag in ts if tag.startswith(PERFORMER_TAG_PREFIX)
            ]
            performers = all_performers[:CARD_PERFORMERS]
            performer_names = {normalize_entity_name(name) for name in all_performers}
            visible_tags = canonical_tags or [t for t in ts if not t.startswith(PERFORMER_TAG_PREFIX)]
            r["tags"] = [
                tag for tag in visible_tags
                if tag_cat(tag) in (
                    "general", "relationship", "role", "appearance", "scene", "story", "position",
                )
                and normalize_entity_name(tag) not in performer_names
            ][:4]
            r["performers"] = performers
            refs = performer_refs.get(r["id"], [])
            r["performer_entities"] = refs[:CARD_PERFORMERS]
            r["creator_entity"] = creator_refs.get(r["id"])
            if r["creator_entity"]:
                r["creator"] = r["creator_entity"]["name"]
            r["performer_total"] = len(refs) or len(all_performers)
            r["_entity_kinds"] = tuple(canonical)


def attach_studio_refs(contract: WebContract, rows: list[dict]) -> None:
    refs: dict[str, dict] = {}
    for row in rows:
        studio = row.get("studio")
        if not studio:
            continue
        if studio not in refs:
            refs[studio] = {"name": studio, "has_logo": contract.has_logo(studio),
                            "logo_version": contract.logo_version(studio)}
        row["studio_ref"] = refs[studio]


def con_tags(contract: WebContract, ids, qm):
    with contract.read_connection() as c:
        visible, vis_params = tag_not_hidden_sql(c, 't.asset_id', 'peach_normalize(t.tag)')
        rows = c.execute(
            f"SELECT t.asset_id,t.tag FROM asset_tag t WHERE t.asset_id IN ({qm}) AND {visible}",
            [*ids, *vis_params]).fetchall()
        return visible_identity_data(c, [], rows, tag_column=1)[1]


def visible_identity_data(connection, canonical, legacy, *, tag_column=0):
    """身份与兼容演员标签共用展示范围，来源记录保持完整。"""
    excluded = entities.male_performer_ids(connection)
    if not excluded:
        return canonical, legacy
    marks = ','.join('?' for _ in excluded)
    names = connection.execute(
        f'SELECT canonical_name FROM entity WHERE id IN ({marks}) UNION ALL '
        f'SELECT alias FROM entity_alias WHERE entity_id IN ({marks})', (*excluded, *excluded))
    hidden = {normalize_entity_name(row[0]) for row in names}
    canonical = [row for row in canonical if row[0] not in excluded]
    legacy = [row for row in legacy if not row[tag_column].startswith(PERFORMER_TAG_PREFIX)
              or normalize_entity_name(row[tag_column].removeprefix(PERFORMER_TAG_PREFIX)) not in hidden]
    return canonical, legacy


def con_entities(contract: WebContract, ids, qm):
    with contract.read_connection() as connection:
        excluded = entities.male_performer_ids(connection)
        visible, vis_params = tag_not_hidden_sql(connection, 'ae.asset_id', 'e.normalized_name')
        rows = connection.execute(
            f"SELECT DISTINCT ae.asset_id,e.id,e.kind,e.canonical_name "
            f"FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
            f"WHERE ae.asset_id IN ({qm}) "
            "AND e.kind IN ('tag','performer','creator','studio','series') "
            f"AND (e.kind<>'tag' OR {visible}) "
            "ORDER BY ae.asset_id,e.kind,e.canonical_name", [*ids, *vis_params],
        ).fetchall()
        return [row for row in rows if row[1] not in excluded]


def entity_ref(contract: WebContract, kind: str, entity_id, name: str) -> dict:
    """身份引用：id、名字，加上「实体图取不取得到」和这张图的取景。

    卡片头像、详情页身份格和沉浸模式的署名圈都读这一份，所以标志跟着引用走，不由
    各处自己再问一遍。缺了它，这些位置只能无条件出 `<img>`、等 `/entity-image` 回
    404 再把图摘掉——一个作品详情页实测就是 5 个这样的 404，而那条响应不带缓存头。

    取景和标志是同一个道理，而且更急：读这份引用的位置全都拿不到第二份数据，没有
    它就只能几何居中。人脸落在画面顶上的那批（`focus.pct` 为 0）在这些圆框里正好
    被裁掉脑袋——出镜者那一排实测五个人有四个是这样。没装图就没有 sidecar，那时
    不去问盘。
    """
    has_image = contract.has_entity_image(kind, entity_id)
    ref = {"id": entity_id, "name": name, "has_image": has_image}
    if has_image:
        ref["image_version"] = contract.entity_image_version(kind, entity_id)
        ref["avatar_focus"] = contract.avatar_focus(kind, entity_id)
    if kind == 'creator':
        from .follow_assets import ROOT_NAME, prioritize_avatar_urls
        from .follow_identity import creator_avatar_refs
        urls = prioritize_avatar_urls(Path(contract.candidate_root) / ROOT_NAME,
                                      creator_avatar_refs(contract).get(entity_id, []))
        if urls:
            ref['source_avatar_url'] = urls[0]
            ref['source_avatar_fallbacks'] = urls[1:]
    return ref


def attach_entity_aliases(connection, rows):
    """筛选选项按实体批量带出可检索别名。"""
    ids = sorted({row['id'] for row in rows if row.get('id')})
    if not ids:
        return
    aliases = {}
    for entity_id, alias in connection.execute(
            "SELECT DISTINCT entity_id,alias FROM entity_alias WHERE entity_id IN (" +
            ','.join('?' for _ in ids) + ") ORDER BY alias", ids):
        aliases.setdefault(entity_id, []).append(alias)
    for row in rows:
        row['aliases'] = [alias for alias in aliases.get(row.get('id'), [])
                          if entities.is_identity_alias(row.get('kind', 'performer'), alias)]


def attach_avatar_availability(contract: WebContract, rows, key="rep",
                               flag="has_avatar"):
    """给带代表作 id 的行标上「`/avatar` 取不取得到」。

    判据要看接触印相在不在盘上，一次批量取路径——逐行查库就是 N+1，顶栏一次 30 行。
    「还没裁过但印相还在」算取得到：`/avatar` 按需生成，把这种也判成没有等于把点一下
    就有的头像永远关掉。

    发布账号缺少本人或出演职业依据（不过 `work_portrait_predicate`）时，代表作画面照样
    当头像，同时标 `avatar_stand_in`：那是代表作画面，不是账号本人。资料页、索引、搜索、
    口味榜与统计都从这里拿这个标志（ADR-0099）。
    """
    ids = sorted({int(row[key]) for row in rows if row.get(key)})
    paths: dict[int, str | None] = {}
    entity_ids = sorted({int(row.get('entity_id') or row.get('id')) for row in rows
                         if row.get('entity_id') or row.get('id')})
    accounts: set[int] = set()
    if ids:
        marks = ",".join("?" * len(ids))
        with contract.read_connection() as connection:
            paths = {row[0]: row[1] for row in connection.execute(
                f"SELECT id,snapshot_path FROM asset WHERE id IN ({marks})", ids)}
            if entity_ids:
                entity_marks = ','.join('?' for _ in entity_ids)
                from .entity_classification import work_portrait_predicate
                accounts = {row[0] for row in connection.execute(
                    f"SELECT e.id FROM entity e WHERE e.id IN ({entity_marks}) AND NOT (" +
                    work_portrait_predicate(connection) + ")", entity_ids)}
    for row in rows:
        rep = row.get(key)
        entity_id = row.get('entity_id') or row.get('id')
        row[flag] = bool(rep) and contract.has_avatar(rep, paths.get(int(rep)))
        row.pop('avatar_stand_in', None)
        if row[flag] and entity_id in accounts:
            row['avatar_stand_in'] = True


def attach_card_performers(contract: WebContract, rows):
    """给各类视频卡片补同一份表演者资料，避免首页/相关/复核卡片各说各话。"""
    if not rows:
        return
    attach_saved_follow_cards(contract, rows)
    ids = [row["id"] for row in rows]
    qm = ",".join("?" * len(ids))
    names: dict[int, list[str]] = {}
    refs: dict[int, list[dict[str, object]]] = {}
    creator_refs: dict[int, dict[str, object]] = {}
    for asset_id, entity_id, kind, name in con_entities(contract, ids, qm):
        if kind == "creator" and asset_id not in creator_refs:
            creator_refs[asset_id] = entity_ref(contract, kind, entity_id, name)
        if kind != "performer":
            continue
        names.setdefault(asset_id, []).append(name)
        refs.setdefault(asset_id, []).append(
            entity_ref(contract, "performer", entity_id, name))
    attach_creator_reference_details(contract, creator_refs.values())
    for row in rows:
        row["performers"] = names.get(row["id"], [])[:CARD_PERFORMERS]
        row["performer_entities"] = refs.get(row["id"], [])[:CARD_PERFORMERS]
        row["creator_entity"] = creator_refs.get(row["id"])
        if row["creator_entity"]:
            row["creator"] = row["creator_entity"]["name"]
        row["performer_total"] = len(names.get(row["id"], []))


def attach_creator_reference_details(contract: WebContract, refs):
    """署名引用携带可信角色与资料页同源的代表作头像，按实体批量取数。"""
    refs = list(refs)
    ids = sorted({ref['id'] for ref in refs})
    if not ids:
        return
    from .entity_classification import summaries
    with contract.read_connection() as connection:
        roles = summaries(connection, ids)
        portraits = [dict(row) for row in connection.execute(
            "SELECT e.id,(SELECT a.id FROM asset_entity ae CROSS JOIN asset a ON a.id=ae.asset_id "
            "WHERE ae.entity_id=e.id AND a.medium='video' AND a.snapshot_path IS NOT NULL "
            "ORDER BY a.size DESC LIMIT 1) rep FROM entity e "
            f"WHERE e.id IN ({','.join('?' for _ in ids)})", ids)]
    attach_avatar_availability(contract, portraits)
    by_id = {row['id']: row for row in portraits}
    for ref in refs:
        categories = roles.get(ref['id'], {}).get('identity_categories', [])
        if categories:
            ref['identity_categories'] = categories
        portrait = by_id.get(ref['id'], {})
        if portrait.get('has_avatar'):
            ref.update(rep=portrait['rep'], has_avatar=True)
            if portrait.get('avatar_stand_in'):
                ref['avatar_stand_in'] = True


def attach_saved_follow_cards(contract: WebContract, rows):
    """已保存在线卡片使用关注来源的封面与内容标签。"""
    from .follow_store import FollowStore
    from .web_follow import _item_tags, _thumb_url

    ids = [row["id"] for row in rows if row.get("location") == "online"]
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    with contract.read_connection() as connection:
        linked = connection.execute(
            FollowStore._SELECT + f" WHERE i.asset_id IN ({marks}) ORDER BY i.id", ids,
        ).fetchall()
    by_asset = {}
    for record in linked:
        item = FollowStore._row(record)
        by_asset.setdefault(item.asset_id, item)
    for row in rows:
        item = by_asset.get(row["id"])
        if item is None or row.get("location") != "online":
            continue
        row["follow_item_id"] = item.id
        row["follow_thumb_url"] = _thumb_url(item)
        row["follow_tags"] = _item_tags(item)




def _edition_label(row: dict, tags: tuple[str, ...] = (), source_names: tuple[str, ...] = ()) -> str:
    """这一份是哪个版次（`catalog_vocabulary` 的版次 id）。

    判据只有 `jav_edition_badges` 一份。自己按文件名再写一套「像不像无码」的判断，
    会和卡片上已经显示的徽章各说各话——同一个文件，角标写着无码、分组却当它是正片。
    """
    return _edition_badge(row.get('name'), row.get('code'), tuple(tags), tuple(source_names))


@lru_cache(maxsize=65536)
def _edition_badge(name, code, tags: tuple[str, ...], source_names: tuple[str, ...]) -> str:
    # 分组快照每次重算都要判一遍；判据只看这四样，按它们记住。
    badges = jav_edition_badges(name, code, tags, source_names)
    return str(badges[0]) if badges else CENSORED


_EDITION_TAG_NAMES = (
    "ai去码", "无码破解", "无码流出", "无码",
    "中文字幕", "内嵌字幕", "外挂字幕", "中字",
)


def _group_title(code: str, row: dict, fallback: str) -> dict:
    """聚合卡片的标题：规范番号；一个番号都取不到时用固定说法，`title_code` 给前端取当前语言。"""
    title = code or str(row.get("code") or "")
    if title:
        return {"title": title}
    return {"title": interface_text.text(f"server:{fallback}"), "title_code": fallback}


def _edition_rows(contract: WebContract, codes) -> list[dict]:
    keys = {normalise_code_key(code) for code in codes if str(code or '').strip()}
    return [row for row in _catalog_group_rows(contract)
            if normalise_code_key(row.get('code')) in keys and row.get('disposal') is None]


def _catalog_group_rows(contract: WebContract) -> list[dict]:
    """规范番号、版次、探测规格共用一次全库只读快照（仅取 8 个版次证据标签，免去 50 万行无关标签）。"""
    return _group_cached(contract, 'catalog-group-rows', lambda: _read_group_rows(contract))


def _read_group_rows(contract: WebContract) -> list[dict]:
    tag_marks = ",".join("?" for _ in _EDITION_TAG_NAMES)
    with contract.read_connection() as connection:
        rows = [dict(row) for row in connection.execute(
            "SELECT id,name,path,code,size,duration,width,height,ctx_orient,disposal,catalog_title,field_owners "
            "FROM asset "
            "WHERE medium='video' "
            "AND COALESCE(disposal,'')<>'vanished' AND NOT peach_is_local_extra(name,path) ORDER BY id",
        )]
        if not rows:
            return []
        # 版次判据 `_edition_evidence` 仅检查 8 个固定版次标签，只拉这 8 个标签即可避免 40-50 万行回表。
        tags: dict[int, list[str]] = {}
        for row in connection.execute(
                "SELECT ae.asset_id aid, e.canonical_name name FROM asset_entity ae "
                "JOIN entity e ON e.id=ae.entity_id "
                f"WHERE e.kind='tag' AND e.normalized_name IN ({tag_marks})",
                _EDITION_TAG_NAMES):
            tags.setdefault(int(row["aid"]), []).append(str(row["name"]))
    sources = dict(_download_source_names(contract))
    coded = []
    for row in rows:
        row['raw_code'] = row['code']
        row['code'] = row['code'] or _filename_fc2_code(row['name'])
        if not row['code']:
            continue
        row["edition"] = _edition_label(row, tuple(tags.get(int(row["id"]), ())),
                                        sources.get(int(row["id"]), ()))
        coded.append(row)
    return coded


def _catalog_duplicate_group_rows(contract: WebContract, *, allow_stale: bool = True) -> list[dict]:
    """重复番号先行过滤的精简分组快照：仅对 `COUNT(*) >= 2` 的同番号资产读完整列与 8 个版次标签。

    约 96% 的单文件番号永远不构成版次组或分卷组；把它们在扫描阶段直接筛掉后，
    5 万视频冷构建耗时由 ~7 秒降至 ~0.15-0.30 秒（>23x），结果与全量快照完全等价。
    """
    return _group_cached(
        contract, 'catalog-dup-group-rows', lambda: _read_duplicate_group_rows(contract),
        allow_stale=allow_stale,
    )


def _read_duplicate_group_rows(contract: WebContract) -> list[dict]:
    from .catalog_rules import sql_is_local_extra
    media_roots = contract.database.media_roots
    tag_marks = ",".join("?" for _ in _EDITION_TAG_NAMES)
    by_code: dict[str, list[int]] = {}
    with contract.read_connection() as connection:
        for aid, code in connection.execute(
            "SELECT id, code FROM asset "
            "WHERE medium='video' AND COALESCE(disposal,'')<>'vanished' "
            "AND code IS NOT NULL AND code<>''"
        ):
            ck = normalise_code_key(code)
            if ck:
                by_code.setdefault(ck, []).append(int(aid))
        for aid, name in connection.execute(
            "SELECT id, name FROM asset "
            "WHERE medium='video' AND COALESCE(disposal,'')<>'vanished' "
            "AND (code IS NULL OR code='') AND (name LIKE '%FC%' OR name LIKE '%PPV%')"
        ):
            eff = _filename_fc2_code(name)
            if eff:
                ck = normalise_code_key(eff)
                if ck:
                    by_code.setdefault(ck, []).append(int(aid))
        dup_ids = sorted(aid for ids in by_code.values() if len(ids) >= 2 for aid in ids)
        if not dup_ids:
            return []
        rows: list[dict] = []
        tags: dict[int, list[str]] = {}
        for offset in range(0, len(dup_ids), 800):
            chunk = dup_ids[offset:offset + 800]
            marks = ",".join("?" for _ in chunk)
            for row in connection.execute(
                "SELECT id,name,path,code,size,duration,width,height,ctx_orient,disposal,catalog_title,field_owners "
                f"FROM asset WHERE id IN ({marks}) ORDER BY id",
                chunk,
            ):
                if sql_is_local_extra(row["name"], row["path"], media_roots):
                    continue
                rows.append(dict(row))
            for aid, tag_name in connection.execute(
                "SELECT ae.asset_id, e.canonical_name FROM asset_entity ae "
                "JOIN entity e ON e.id=ae.entity_id "
                f"WHERE ae.asset_id IN ({marks}) AND e.kind='tag' AND e.normalized_name IN ({tag_marks})",
                (*chunk, *_EDITION_TAG_NAMES),
            ):
                tags.setdefault(int(aid), []).append(str(tag_name))
    sources = dict(_download_source_names(contract))
    coded: list[dict] = []
    for row in rows:
        row['raw_code'] = row['code']
        row['code'] = row['code'] or _filename_fc2_code(row['name'])
        if not row['code']:
            continue
        row["edition"] = _edition_label(row, tuple(tags.get(int(row["id"]), ())),
                                        sources.get(int(row["id"]), ()))
        coded.append(row)
    return coded


def _edition_groups(contract: WebContract, codes) -> dict[str, list[dict]]:
    """播放版本按规范番号归组，分卷属于各自的版本。"""
    keys = {normalise_code_key(code) for code in codes}
    return {code: group for code, group in _group_cached(
        contract, 'catalog-edition-groups', lambda: _derive_edition_groups(contract),
    ).items() if code in keys}


def _derive_edition_groups(contract: WebContract, *, allow_stale: bool = True) -> dict[str, list[dict]]:
    candidates: dict[str, list[dict]] = {}
    for row in _catalog_duplicate_group_rows(contract, allow_stale=allow_stale):
        if row.get('disposal') is None:
            candidates.setdefault(normalise_code_key(row.get("code")), []).append(row)
    groups: dict[str, list[dict]] = {}
    for code, items in candidates.items():
        if len(items) < 2:
            continue
        versions = partition_versions(items)
        if not foldable_versions(versions):
            continue
        versions.sort(key=lambda version: (
            EDITION_ORDER.index(version['signature'][0])
            if version['signature'][0] in EDITION_ORDER else len(EDITION_ORDER), version['id']))
        labels = version_label_parts(versions)
        groups[code] = [dict(row, version_id=version['id'], version_label=label_text(parts),
                             version_label_parts=parts, version_multipart=version['multipart'])
                        for version, parts in zip(versions, labels) for row in version['items']]
    return groups


def attach_edition_groups(contract: WebContract, rows,
                          shown: Callable[[dict], bool] | None = None) -> None:
    """给列表卡挂上同番号的版次组，不写账本。

    用户实测：`ABF-234` 与 `ABF-234 UN` 是两张并排的卡，`ABF-216` 也是。它们是同一部
    片的两个版次，占两个格子只是让人多滚一屏，还得自己认哪个是无码。
    按画幅筛的列表里版本数与版本名只算同画幅的文件，口径同 `attach_multipart_groups`；
    只剩一个版本时 `count` 为 1，卡片不标版本数。`key` 与 `seed_id` 仍是整组的。
    """
    if not rows:
        return
    groups = _edition_groups(contract, [row.get("code") or _filename_fc2_code(row.get('name')) for row in rows])
    for row in rows:
        code = normalise_code_key(row.get("code") or _filename_fc2_code(row.get('name')))
        group = groups.get(code)
        if not group or not any(item["id"] == row["id"] for item in group):
            continue
        members = [item for item in group if shown(item)] if shown else group
        members = members or group
        # 版本名按 zh-CN 渲染的原文在 `editions`，同序的 `editions_parts` 是按段的写法，界面按语言拼。
        labels = {item['version_label']: item['version_label_parts'] for item in members}
        row["edition_group"] = {
            "key": code,
            **_group_title(code, row, "labels.webCatalog.editionGroup"),
            "count": len({item['version_id'] for item in members}),
            "seed_id": group[0]["id"],
            "item_ids": [item["id"] for item in members],
            "editions": list(labels), "editions_parts": list(labels.values()),
        }


def q_editions(contract: WebContract, args):
    """按版次次序返回同一番号的全部版本。"""
    asset_id = int(args["id"])
    with contract.read_connection() as connection:
        seed = connection.execute(
            "SELECT id,code,name FROM asset WHERE id=? AND medium='video' "
            "AND disposal IS NULL",
            (asset_id,),
        ).fetchone()
    if not seed:
        return {"error": "edition group not found"}
    code = normalise_code_key(seed['code'] or _filename_fc2_code(seed['name']))
    group = _edition_groups(contract, [code]).get(code, [])
    if not group or not any(item["id"] == asset_id for item in group):
        return {"error": "edition group not found"}
    items = []
    for row in group:
        item = q_item(contract, row["id"])
        # `edition_label` 是 zh-CN 原文，`edition_label_parts` 按段给界面按语言拼，`edition` 是版次 id（配色用）。
        item.update(edition_label=row['version_label'], edition_label_parts=row['version_label_parts'],
                    edition=row['edition'], version_id=row['version_id'])
        parts = [member for member in group if member['version_id'] == row['version_id']]
        if row['version_multipart']:
            item.update(_part_labels(parts)[row['id']])
        items.append(item)
    return {"title": code or str(seed["code"]),
            "count": len({row['version_id'] for row in group}), "items": items}


def multipart_groups(contract: WebContract, *, allow_stale: bool = True) -> dict[str, list[dict]]:
    """全库的分卷作品：规范番号 → 按播放次序排好的各卷。

    作品计数（`video_work_key`）、卡片折叠（`attach_multipart_groups`）、分卷队列
    （`q_parts`）与相关推荐去重都读这一份，判据只此一处。范围与作品计数的口径相同：
    进了回收站的卷仍属于这部作品，只有已消失的文件不算；卡片和队列只摆在库的那几卷
    （`_live_parts`）。裸名首卷没有标记，由 `ordered_multipart_items` 定夺。
    """
    def derive():
        candidates: dict[str, list[dict]] = {}
        for row in _catalog_duplicate_group_rows(contract, allow_stale=allow_stale):
            code = normalise_code_key(row['code'])
            if code:
                candidates.setdefault(code, []).append(row)
        groups = {}
        for code, items in candidates.items():
            if len(items) < 2:
                continue
            versions = partition_versions(items)
            for version in versions:
                if version['multipart']:
                    key = code if len(versions) == 1 else f"{code}:{version['id']}"
                    groups[key] = version['items']
        return groups
    return _group_cached(contract, "catalog-multipart-groups", derive, allow_stale=allow_stale)


def _live_parts(group) -> list[dict]:
    """一套分卷里还在库的那几卷；只剩一卷时不再成套，卡片照单个文件摆。"""
    live = [item for item in group if item.get("disposal") is None]
    return live if len(live) > 1 else []


def derive_work_group_ids(contract: WebContract, *, allow_stale: bool = True) -> dict[int, int]:
    """多文件版次组/分卷组的 `asset_id -> 负整数群 id` 映射（单文件缺省即正整数 `asset_id`）。"""
    def derive():
        editions = _group_cached(
            contract, 'catalog-edition-groups',
            lambda: _derive_edition_groups(contract, allow_stale=allow_stale),
            allow_stale=allow_stale,
        )
        keys: dict[int, int] = {}
        next_gid = -1
        for group in editions.values():
            gid = next_gid
            next_gid -= 1
            for item in group:
                keys[int(item['id'])] = gid
        for group in multipart_groups(contract, allow_stale=allow_stale).values():
            gid = next_gid
            next_gid -= 1
            for item in group:
                keys.setdefault(int(item['id']), gid)
        return keys
    return _group_cached(contract, 'catalog-video-work-group-ids', derive, allow_stale=allow_stale)


def video_work_key(contract: WebContract, connection) -> str:
    """分卷与版本按一部作品计数，其余文件各自计数（纯整数返回，免去 5 万行文本构造与字符串排序）。"""
    keys = derive_work_group_ids(contract)
    connection.create_function('peach_video_work_key', 1,
                               lambda asset_id: keys.get(asset_id, asset_id),
                               deterministic=True)
    return 'peach_video_work_key(a.id)'


def attach_multipart_groups(contract: WebContract, rows,
                            shown: Callable[[dict], bool] | None = None) -> None:
    """Annotate list cards with one derived multipart release, without ledger writes.

    按画幅筛的列表（`shown` 见 `orientation_member`）里，卷数、成员与合计只算同画幅的
    那几卷：FC2-PPV-3189161 前三卷横屏、后两卷竖屏，竖屏带里的卡写「2 卷」和两卷的合计，
    首页主网格（排除竖屏）写「3 卷」和三卷的合计。只剩一卷时 `count` 为 1，卡片按单卷画。
    `key` 与 `seed_id` 仍是整部作品的，折叠去重与分卷队列认同一部作品。
    """
    if not rows:
        return
    groups = _parts_by_asset(contract)
    for row in rows:
        key, all_parts = groups.get(int(row['id']), ('', []))
        code = normalise_code_key(all_parts[0]['code']) if all_parts else ''
        group = _live_parts(all_parts)
        if not any(item["id"] == row["id"] for item in group):
            continue
        members = [item for item in group if shown(item)] if shown else group
        members = members or group
        row["part_group"] = {
            "key": key,
            **_group_title(code, row, "labels.webCatalog.partGroup"),
            "count": len(members),
            "seed_id": group[0]["id"],
            "item_ids": [item["id"] for item in members],
            "total_duration": sum(float(item.get("duration") or 0) for item in members),
            "total_size": sum(int(item.get("size") or 0) for item in members),
        }


def q_parts(contract: WebContract, args):
    """Return an explicitly marked multipart release in playback order."""
    asset_id = int(args["id"])
    with contract.read_connection() as connection:
        seed = connection.execute(
            "SELECT id,code FROM asset WHERE id=? AND medium='video' "
            "AND disposal IS NULL",
            (asset_id,),
        ).fetchone()
    if not seed:
        return {"error": "multipart release not found"}
    group = _parts_by_asset(contract).get(asset_id, ('', []))[1]
    code = normalise_code_key(group[0]['code']) if group else ''
    live = {item["id"] for item in _live_parts(group)}
    if asset_id not in live:
        return {"error": "multipart release not found"}
    items = []
    labels = _part_labels(group)
    for row in group:
        if row['id'] not in live:
            continue
        item = q_item(contract, row['id'])
        item.update(labels[row['id']])
        items.append(item)
    return {"title": code or str(seed["code"]), "count": len(items), "items": items}


def _parts_by_asset(contract: WebContract) -> dict[int, tuple[str, list[dict]]]:
    return _group_cached(contract, 'catalog-parts-by-asset', lambda: {
        int(row['id']): (key, group) for key, group in multipart_groups(contract).items() for row in group})


#: FC2 合集本篇与特典那一卷的卷标。
FC2_MAIN_PART_CODE = 'labels.catalogParts.main'
FC2_BONUS_PART_CODE = 'labels.catalogParts.bonus'


def _part_label(label: str) -> dict:
    """卷标字段 `part_label`：数字、字母卷标原样给，界面自己按语言写「第 N 卷」；FC2 的本篇与特典
    另带 `part_label_code`，原字段是 zh-CN 原文。"""
    if label == FC2_MAIN_PART:
        return coded('part_label', Said(FC2_MAIN_PART_CODE))
    if label.startswith(FC2_BONUS_PREFIX):
        return coded('part_label', Said(FC2_BONUS_PART_CODE, number=int(label[len(FC2_BONUS_PREFIX):])))
    return {'part_label': label}


def _part_labels(group: list[dict]) -> dict[int, dict]:
    # 卷号后面还挂着版次或修复标记时（`PPT-018-1-uncensored.mp4`），剥掉组内共有的
    # 那段尾缀才取得到卷标；这一步和分组用的是同一个判据。卷标按整套算，进了回收站
    # 的那一卷只是不进队列，后面几卷的卷标不跟着前移。
    stripped = names_without_shared_part_tail(group) or [""] * len(group)
    has_bonus = any(fc2_collection_label(row).startswith(FC2_BONUS_PREFIX) for row in group)
    labels = {}
    for position, (row, bare) in enumerate(zip(group, stripped), 1):
        marker = part_marker(bare) or part_marker(str(row.get("name") or ""))
        # 裸名首卷没有标记，卷标按队列位置给；有标记时沿用文件名里的写法。
        label = fc2_collection_label(row)
        labels[row['id']] = _part_label(label if has_bonus and label else
                                        (marker.upper() if marker.isalpha() else marker) or str(position))
    return labels

def label_makers(contract: WebContract, c, aid) -> dict[int, dict]:
    """这部作品上哪些厂牌是某家片商旗下的 label（ADR-0049），键是 label 的实体 id。

    值是要并进那条厂牌引用的 `{"makers": [...]}`：详情里厂牌组旁多一组「片商」，只是
    链接，作品仍挂在 label 上。上级可以一级套一级（ADR-0051），列表从近到远排，
    素人ホイホイpower 的作品列出「素人ホイホイ、妄想族」。深度上限只防坏数据成环。
    """
    chains: dict[int, dict] = {}
    for label_id, maker_id, name in c.execute(
            "WITH RECURSIVE up(label_id,maker_id,depth) AS ("
            "SELECT lm.label_id,lm.maker_id,1 FROM label_maker lm WHERE lm.label_id IN "
            "(SELECT entity_id FROM asset_entity WHERE asset_id=?) "
            "UNION ALL SELECT up.label_id,lm.maker_id,up.depth+1 FROM up "
            "JOIN label_maker lm ON lm.label_id=up.maker_id WHERE up.depth<8) "
            "SELECT up.label_id,e.id,e.canonical_name FROM up JOIN entity e ON e.id=up.maker_id "
            "ORDER BY up.label_id,up.depth", (aid,)):
        makers = chains.setdefault(label_id, {"makers": []})["makers"]
        if all(maker["id"] != maker_id for maker in makers):
            makers.append({"id": maker_id, "name": name, "has_logo": contract.has_logo(name),
                           "logo_version": contract.logo_version(name)})
    return chains


#: 云下载落地后还没处理完的那几档：识别正片、采集资料与整理都在这一段里。
DOWNLOAD_POSTPROCESS_ACTIVE = ("pending", "queued", "running")


def processing_assets(contract: WebContract, connection) -> dict[int, str]:
    """此刻还在补资料的作品，值是在补它的那类任务（`task_key`）。

    三处来源：在跑的定向扫描与采集那一批（整库处理不算，它说明不了某一部缺什么，只算它此刻
    正在处理的那一部）、云下载落地后还没处理完的正片。只读内存状态与任务表，不按缺哪些字段猜。
    """
    found: dict[int, str] = {}
    job = getattr(contract, "library_processing_job", None)
    state = job.snapshot() if job is not None else None
    if state and state.get("status") in ("running", "pausing", "paused"):
        scope = state.get("asset_ids")
        current = state.get("current_asset_id")
        for value in [*(scope if isinstance(scope, list) else []), current]:
            if isinstance(value, int):
                found[value] = "library-processing"
    try:
        rows = connection.execute(
            "SELECT asset_id FROM download_task WHERE asset_id IS NOT NULL AND postprocess_state IN "
            f"({','.join('?' for _ in DOWNLOAD_POSTPROCESS_ACTIVE)})", DOWNLOAD_POSTPROCESS_ACTIVE).fetchall()
    except sqlite3.OperationalError:
        # 迁移前的只读副本还没有下载任务表。
        rows = []
    for row in rows:
        found.setdefault(int(row[0]), "download-postprocess")
    return found


def processing_work(task_keys) -> list[dict]:
    """把在补资料的任务种类写成页面读的那一种形状，同一类只报一次。"""
    from .task_runs import task_label
    return [{"task_key": key, "label": task_label(key), "status": "running"}
            for key in dict.fromkeys(task_keys)]


def item_pending_work(contract: WebContract, asset_id: int) -> list[dict]:
    """刚入库还在补资料的那一部：详情据此显示「补全中」并定时重取，补完就是空列表。"""
    with contract.read_connection() as c:
        busy = processing_assets(contract, c).get(asset_id)
    return processing_work([busy] if busy else [])


def _user_created_ids(c, canonical) -> set[int]:
    """详情里的人物与公司哪些是编辑框里新建的档案：带个小标记，和刮来的放在一起时认得出来（ADR-0165）。"""
    identity_ids = sorted({int(row[0]) for row in canonical if row[1] != "tag"})
    if not identity_ids:
        return set()
    return {int(row[0]) for row in c.execute(
        "SELECT id FROM entity WHERE id IN (" + ",".join("?" * len(identity_ids)) + ") "
        "AND json_extract(metadata_json,'$.user_created')=1", identity_ids)}


def _official_tag_names(legacy_rows) -> set[str]:
    """扁平标签里来自官方来源的那几个，详情给它们标「官方」。"""
    return {
        normalize_entity_name(tag)
        for tag, source in legacy_rows
        if str(source or "").startswith("javinizer:")
        and str(source or "").endswith(":tag")
        and SOURCE_SPECS.get(str(source).split(":", 2)[1], None)
        and SOURCE_SPECS[str(source).split(":", 2)[1]].official
    }


def _network_playback_only(path: str | None) -> bool:
    """本机播放器打不开、只能交给访问设备的播放器或网络播放地址：STRM 等非文件条目和直连 SMB 媒体。"""
    from .local_playback import FILE_EXTENSIONS
    from .smb_media import configured_root
    path = path or ''
    return (Path(path).suffix.lower() not in FILE_EXTENSIONS
            or configured_root(path, settings_file.active()) is not None)


def q_item(contract: WebContract, aid):
    """按 id 直取。
    ⚠️ 没有这个接口时，前端只能用「带筛选条件再查一遍然后 find」的绕法：
       limit 被覆盖成 1 → find 必然失败 → 走兜底 items[0]，
       于是**每次点击都打开同一个默认列表首项**（一个 12.6 GB 的 PikPak 文件），
       既显示错条目，又反复拉计费流量。按 id 取就按 id 取。"""
    with contract.read_connection() as c:
        r = c.execute(
            "SELECT id,location,path,name,medium,catalog_title,original_title,creator,studio,code,"
            "release_date,size,duration,width,height,field_owners,mutation_revision,"
            "ctx_length,ctx_orient,snapshot_path,play_count,leave_ratio,feedback,disposal,disposal_reason,"
            "rating,o_count,play_seconds,max_reached,seek_count,region,"
            f"{effective_region_sql('asset')} AS effective_region,"
            "COALESCE((SELECT p.liked FROM asset_preference p WHERE p.asset_id=asset.id "
            f"AND p.profile_id='{DEFAULT_PROFILE_ID}'),0) AS liked,"
            "COALESCE((SELECT p.reason FROM asset_preference p WHERE p.asset_id=asset.id "
            f"AND p.profile_id='{DEFAULT_PROFILE_ID}'),'') AS like_reason,"
            "COALESCE((SELECT g.wanted FROM asset_quality_goal g WHERE g.asset_id=asset.id "
            f"AND g.profile_id='{DEFAULT_PROFILE_ID}'),0) AS better_version,"
            "COALESCE((SELECT g.reason FROM asset_quality_goal g WHERE g.asset_id=asset.id "
            f"AND g.profile_id='{DEFAULT_PROFILE_ID}'),'') AS better_version_reason,"
            "EXISTS(SELECT 1 FROM watch_queue w WHERE w.asset_id=asset.id "
            f"AND w.profile_id='{DEFAULT_PROFILE_ID}') AS watch_later FROM asset WHERE id=?", (aid,)).fetchone()
        if not r:
            return {"error": "not found"}
        d = dict(r)
        d["sample_images"] = sample_images.detail_refs(c, d.get("code"))
        # 真相字段的字段级归属随详情一起下发：页面要显示某个值是谁写的、还能不能
        # 被自动写入者改，`mutation_revision` 则是编辑时回传的乐观并发凭据。
        from .item_edit import field_sources
        d["field_sources"] = field_sources(d.get("field_owners"))
        d["field_owners"] = parse_owners(d.get("field_owners"))
        d["mutation_revision"] = int(d.get("mutation_revision") or 0)
        # 在线资产的 `path` 是来源作品页，不是可播地址；能播的那条代理在
        # `/follow-stream?id=<follow_item>`。保存时写的是 `follow_item.asset_id`，
        # 反查一次就能让馆藏详情自己播，不必先跳回关注页。
        if d.get("location") == "online":
            row = c.execute(
                "SELECT id FROM follow_item WHERE asset_id=? ORDER BY id LIMIT 1", (aid,),
            ).fetchone()
            d["follow_item_id"] = int(row[0]) if row else None
        legacy_vis, legacy_vis_params = tag_not_hidden_sql(c, "t.asset_id", "peach_normalize(t.tag)")
        legacy_rows = list(c.execute(
            f"SELECT t.tag,t.source FROM asset_tag t WHERE t.asset_id=? AND {legacy_vis} ORDER BY t.tag",
            [aid, *legacy_vis_params],
        ))
        canon_vis, canon_vis_params = tag_not_hidden_sql(c, "ae.asset_id", "e.normalized_name")
        canonical = list(c.execute(
            "SELECT DISTINCT e.id,e.kind,e.canonical_name FROM asset_entity ae "
            "JOIN entity e ON e.id=ae.entity_id WHERE ae.asset_id=? "
            "AND e.kind IN ('tag','performer','creator','studio','series') "
            f"AND (e.kind<>'tag' OR {canon_vis}) "
            "ORDER BY e.kind,e.canonical_name", [aid, *canon_vis_params],
        ))
        canonical, legacy_rows = visible_identity_data(c, canonical, legacy_rows)
        makers = label_makers(contract, c, aid)
        user_created = _user_created_ids(c, canonical)
    legacy = [row[0] for row in legacy_rows]
    official_tag_names = _official_tag_names(legacy_rows)
    canonical_tags = [name for _, kind, name in canonical if kind == "tag"]
    canonical_performers = [name for _, kind, name in canonical if kind == "performer"]
    canonical_creators = {
        normalize_entity_name(name)
        for _, kind, name in canonical if kind == "creator"
    }
    performers = canonical_performers or [
        tag.removeprefix(PERFORMER_TAG_PREFIX) for tag in legacy
        if tag.startswith(PERFORMER_TAG_PREFIX)
        and normalize_entity_name(tag.removeprefix(PERFORMER_TAG_PREFIX)) not in canonical_creators
    ]
    performer_names = {normalize_entity_name(name) for name in performers}
    tags = [tag for tag in (canonical_tags or [
        tag for tag in legacy if not tag.startswith(PERFORMER_TAG_PREFIX)
    ]) if normalize_entity_name(tag) not in performer_names]
    d["tags"] = [
        {
            "k": tag,
            "cat": tag_cat(tag),
            "official": normalize_entity_name(tag) in official_tag_names,
        }
        for tag in tags if tag not in LENGTH_TAGS
    ]
    d["performers"] = performers
    d["entities"] = {
        kind: [name for _, item_kind, name in canonical if item_kind == kind]
        for kind in ("creator", "performer", "studio", "series")
    }
    d["entity_refs"] = {
        kind: [{**entity_ref(contract, kind, entity_id, name),
                **({"user_created": True} if int(entity_id) in user_created else {})}
               for entity_id, item_kind, name in canonical if item_kind == kind]
        for kind in ("creator", "performer", "studio", "series")
    }
    attach_creator_reference_details(contract, d['entity_refs']['creator'])
    if d["entities"]["creator"]:
        d["creator"] = d["entities"]["creator"][0]
    if d["entities"]["studio"]:
        d["studio"] = d["entities"]["studio"][0]
    d["cost"] = cost_for(d['location'], d.get('path'))
    d["has_thumb"] = contract.has_snapshot(d["snapshot_path"])
    d['has_local_poster'] = _has_local_poster(contract, d['id'])
    attach_artwork_fields(contract, d)
    d['network_playback_only'] = _network_playback_only(d['path'])
    # 编辑资料的封面区要知道现在这张是不是用户换上的（ADR-0165）。
    from .item_cover import cover_state
    d.update(cover_state(contract.cover_root, artwork_key(d['id'], d.get('code'))))
    # 身份格的厂牌位和顶栏小圆片同一条判据：没装标识就不输出 `<img>`。规范厂牌走
    # `entity_refs`，非规范的那条只有扁平 `studio` 字段，两边都要有标志，否则
    # 后者会从「本来能取到图」退化成永远首字母。
    for ref in d["entity_refs"]["studio"]:
        ref["has_logo"] = contract.has_logo(ref["name"])
        ref["logo_version"] = contract.logo_version(ref["name"])
        ref.update(makers.get(ref["id"], {}))
    d["has_studio_logo"] = contract.has_logo(d.get("studio"))
    d["studio_logo_version"] = contract.logo_version(d.get("studio"))
    # 「女优」是番号发行物的行业称谓；creator clip 即使长得像番号也仍是普通内容。
    attach_jav_display_fields(
        d, [tag["k"] for tag in d["tags"]],
        [kind for kind, values in d["entities"].items() if values],
        dict(_download_source_names(contract)).get(d["id"], ()),
    )
    d.pop("snapshot_path", None); d.pop("path", None)
    attach_multipart_groups(contract, [d])
    attach_edition_groups(contract, [d])
    d["pending_work"] = item_pending_work(contract, d["id"])
    return d

def _one_card_per_release(contract: WebContract, source_code, rows: list[dict]) -> list[dict]:
    """一套分卷只留首卷一张卡；和正在看的这部同属一套的一张都不留。

    接着看按共享实体排序，同一部片的几卷实体完全一样，不收拢就会并排占满前几格。
    """
    groups = _parts_by_asset(contract)
    editions = _edition_groups(contract, [row.get('code') or _filename_fc2_code(row.get('name')) for row in rows])
    seen = set()
    source_key = normalise_code_key(source_code) if source_code else ""
    kept = []
    for row in rows:
        key = normalise_code_key(row.get('code') or _filename_fc2_code(row.get('name')))
        edition = editions.get(key, [])
        if any(item['id'] == row['id'] for item in edition):
            if key == source_key or key in seen:
                continue
            seen.add(key)
            kept.append(row)
            continue
        group = _live_parts(groups.get(int(row['id']), ('', []))[1])
        if any(item["id"] == row["id"] for item in group) and (
                key == source_key or row["id"] != group[0]["id"]):
            continue
        kept.append(row)
    return kept

def _name_shared_tags(contract: WebContract, aid, picked, related_tags) -> None:
    """「标签接近」换成共同标签本身（`why_tags`，稀有的在前）。

    只留两边都看得见的标签：排序用的是实体关联，被用户隐藏的标签也在里面。一个都不剩时
    照旧写「标签接近」。"""
    from peach.related import TAG_REASON_CODE, reason_text

    ids = sorted({tag for row in picked for tag in row.get("shared_tags", ())})
    names: dict[int, str] = {}
    if ids:
        with contract.read_connection() as c:
            names = dict(c.execute(
                f"SELECT id,canonical_name FROM entity WHERE id IN ({','.join('?' * len(ids))})",
                ids,
            ))
    source_tags = {tag for _asset_id, tag in con_tags(contract, [aid], "?")}
    for row in picked:
        visible = source_tags & set(related_tags.get(row["id"], ()))
        shared = [names[tag] for tag in row.pop("shared_tags", ()) if names.get(tag) in visible]
        if shared:
            row["why_tags"] = shared[:6]
            codes = [code for code in row.get("why_codes", ()) if code != TAG_REASON_CODE]
            row["why_codes"] = codes
            row["why"] = " · ".join(map(reason_text, codes))


def _related_candidates_from_index(contract: WebContract, aid: int, source_row, source_entity_ids: list[int]):
    """利用侧库倒排整数集计算共享实体 top-4000 候选并补齐 MMR 特征。"""
    from .query_index import query_index_for

    qidx = query_index_for(contract)
    postings = qidx.entity_postings(contract)
    if postings is None:
        return None
    ent_assets, asset_ents = postings
    shared_counts: dict[int, int] = {}
    for eid in source_entity_ids:
        for cand_id in ent_assets.get(int(eid), ()):
            if cand_id != aid:
                shared_counts[cand_id] = shared_counts.get(cand_id, 0) + 1
    if shared_counts:
        conn_proj = qidx.ensure_fresh(contract)
        disliked = (
            {int(r[0]) for r in conn_proj.execute("SELECT id FROM asset_proj WHERE feedback='dislike'")}
            if conn_proj is not None else set()
        )
        for did in disliked:
            shared_counts.pop(did, None)
        top_ids = sorted(shared_counts, key=lambda cid: (-shared_counts[cid], cid))[:4000]
        meta_by_id: dict[int, dict] = {}
        if conn_proj is not None and top_ids:
            for offset in range(0, len(top_ids), 800):
                chunk = top_ids[offset:offset + 800]
                qm = ",".join("?" * len(chunk))
                for r in conn_proj.execute(
                    f"SELECT id, code, name, duration, release_date FROM asset_proj WHERE id IN ({qm})",
                    chunk,
                ):
                    meta_by_id[int(r[0])] = {
                        "id": int(r[0]), "code": r[1] or None, "name": r[2],
                        "duration": r[3], "release_date": r[4],
                    }
        candidate_rows = [meta_by_id[cid] for cid in top_ids if cid in meta_by_id]
    else:
        candidate_rows = []
    candidate_rows = _one_card_per_release(
        contract, source_row["code"] or _filename_fc2_code(source_row["name"]), candidate_rows,
    )
    entities_map = {aid: asset_ents.get(aid, {})}
    for row in candidate_rows:
        entities_map[row["id"]] = asset_ents.get(row["id"], {})
    return candidate_rows, entities_map


def _related_candidates_from_sql(contract: WebContract, c, aid: int, source_row, source_entity_ids: list[int]):
    """侧库不可用时退回两阶段 SQL 取数。"""
    source_marks = ",".join("?" * len(source_entity_ids))
    candidate_rows = [dict(row) for row in c.execute(
        "SELECT a.id,a.code,a.name,a.duration,a.release_date "
        "FROM asset a JOIN asset_entity shared "
        "ON shared.asset_id=a.id WHERE a.medium='video' AND a.id<>? "
        "AND (a.feedback IS NULL OR a.feedback<>'dislike') AND a.disposal IS NULL "
        "AND NOT peach_is_local_extra(a.name,a.path) "
        f"AND shared.entity_id IN ({source_marks}) GROUP BY a.id "
        "ORDER BY count(DISTINCT shared.entity_id) DESC,a.id LIMIT 4000",
        (aid, *source_entity_ids),
    )]
    candidate_rows = _one_card_per_release(
        contract, source_row["code"] or _filename_fc2_code(source_row["name"]), candidate_rows,
    )
    ids = [aid, *(row["id"] for row in candidate_rows)]
    entities_map: dict[int, dict[str, set[int]]] = {asset_id: {} for asset_id in ids}
    for offset in range(0, len(ids), 800):
        batch = ids[offset:offset + 800]
        qm = ",".join("?" * len(batch))
        for asset_id, entity_id, kind in c.execute(
            "SELECT ae.asset_id,ae.entity_id,e.kind FROM asset_entity ae "
            "JOIN entity e ON e.id=ae.entity_id "
            f"WHERE ae.asset_id IN ({qm}) AND e.kind IN "
            "('creator','performer','series','studio','tag')", tuple(batch),
        ):
            entities_map[asset_id].setdefault(kind, set()).add(entity_id)
    return candidate_rows, entities_map


def q_related(contract: WebContract, aid, limit=24):
    """接着看：IDF 抑制泛标签，MMR 避免近重复连续占满列表。"""
    from peach.related import rank_related

    with contract.read_connection() as c:
        source_row = c.execute(
            "SELECT id,code,name,duration,release_date FROM asset WHERE id=?", (aid,),
        ).fetchone()
        if not source_row:
            return {"items": []}
        source_entities = list(c.execute(
            "SELECT DISTINCT ae.entity_id,e.kind FROM asset_entity ae "
            "JOIN entity e ON e.id=ae.entity_id WHERE ae.asset_id=? "
            "AND e.kind IN ('creator','performer','series','studio','tag')", (aid,),
        ))
        if not source_entities:
            return {"items": []}
        COLS = ("id,location,path,name,catalog_title,original_title,creator,studio,code,size,duration,width,height,"
                "ctx_orient,snapshot_path,play_count,leave_ratio,feedback,disposal,o_count")
        source_entity_ids = [row[0] for row in source_entities]
        loaded = _related_candidates_from_index(contract, int(aid), source_row, source_entity_ids)
        if loaded is None:
            loaded = _related_candidates_from_sql(contract, c, int(aid), source_row, source_entity_ids)
        candidate_rows, entities_map = loaded

        def rank_row(row):
            release_date = row.get("release_date") or ""
            return {
                **row, "entities": entities_map[row["id"]],
                "year": int(release_date[:4]) if release_date[:4].isdigit() else None,
            }

        source = rank_row(dict(source_row))
        picked = rank_related(source, (rank_row(row) for row in candidate_rows), limit,
                              seed=f"related:{aid}")
        for row in picked:
            row["_entity_kinds"] = tuple(row["entities"])
            row.pop("entities", None)
            row.pop("year", None)
        if picked:
            picked_ids = [row["id"] for row in picked]
            picked_marks = ",".join("?" * len(picked_ids))
            hydrated = {
                int(row["id"]): dict(row)
                for row in c.execute(
                    f"SELECT {COLS},a.release_date,a.region,"
                    f"{EFFECTIVE_REGION_SQL} AS effective_region "
                    f"FROM asset a WHERE a.id IN ({picked_marks})",
                    picked_ids,
                )
            }
            for row in picked:
                full = hydrated.get(row["id"])
                if full is not None:
                    for key, value in full.items():
                        row.setdefault(key, value)
    attach_card_performers(contract, picked)
    attach_multipart_groups(contract, picked)
    attach_edition_groups(contract, picked)
    related_tags: dict[int, list[str]] = {}
    if picked:
        related_ids = [row["id"] for row in picked]
        marks = ",".join("?" * len(related_ids))
        for asset_id, tag in con_tags(contract, related_ids, marks):
            related_tags.setdefault(asset_id, []).append(tag)
        _name_shared_tags(contract, aid, picked, related_tags)
    sources = dict(_download_source_names(contract))
    for d in picked:
        d["cost"] = cost_for(d['location'], d.get('path'))
        d["has_thumb"] = contract.has_snapshot(d["snapshot_path"])
        d['has_local_poster'] = _has_local_poster(contract, d['id'])
        attach_artwork_fields(contract, d)
        attach_jav_display_fields(
            d, related_tags.get(d["id"], ()), d.pop("_entity_kinds", ()),
            sources.get(d["id"], ()),
        )
        d.pop("release_date", None)
        d.pop("snapshot_path", None)
        d.pop("path", None)
    return {"items": picked[:limit]}

#: 一条资产实际算哪个产地，按三层依次取第一个有值的：资产自己判定的
#: `asset.region`、它名下厂牌或创作者实体的 `entity.region`、番号推断。
#:
#: 这段表达式是产地的唯一口径。页面上标的产地、筛选器筛出来的那批、JAV 页收不收
#: 一部片，全读它算出来的同一列——`regions.py` 讲了为什么推断不直接写进账本，而
#: 只要推断结果不进账本，它就必须在每次查询时算，那就只能有一处算法。
#:
#: 实体那一层按 `studio` 优先于 `creator`：一部片同时挂着厂牌和创作者时，发行体系
#: 由厂牌定——转载这部片的创作者可能是另一个国家的人。
def effective_region_sql(alias: str = "a") -> str:
    """产地表达式，`alias` 是查询里 `asset` 那张表的写法（详情页没起别名）。"""
    return (
        f"COALESCE(NULLIF(trim(COALESCE({alias}.region,'')),''),"
        "(SELECT NULLIF(trim(COALESCE(region_e.region,'')),'') "
        "FROM asset_entity region_ae JOIN entity region_e ON region_e.id=region_ae.entity_id "
        f"WHERE region_ae.asset_id={alias}.id AND region_e.kind IN ('studio','creator') "
        "AND NULLIF(trim(COALESCE(region_e.region,'')),'') IS NOT NULL "
        "ORDER BY CASE region_e.kind WHEN 'studio' THEN 0 ELSE 1 END LIMIT 1),"
        f"infer_region({alias}.code,{alias}.name),'')"
    )


EFFECTIVE_REGION_SQL = effective_region_sql()

CATALOG_LIST_SELECT = (
    "SELECT a.id,a.location,a.path,a.name,a.catalog_title,a.original_title,a.medium,"
    "a.creator,a.studio,a.code,a.release_date,a.size,"
    "a.duration,a.width,a.height,a.ctx_length,a.ctx_orient,a.snapshot_path,"
    f"a.play_count,{_FIRST_SEEN_UTC} AS first_seen,a.last_played,a.leave_ratio,a.feedback,"
    "a.disposal,a.disposal_reason,a.rating,a.o_count,"
    "a.play_seconds,a.max_reached,a.seek_count,a.region,"
    f"{EFFECTIVE_REGION_SQL} AS effective_region,"
    "EXISTS(SELECT 1 FROM watch_queue w WHERE w.asset_id=a.id "
    f"AND w.profile_id='{DEFAULT_PROFILE_ID}') AS watch_later ")

#: JAV 语境下的资产过滤片段。历史缺连字符编号先规范化，但仍必须再有发行证据；
#: 否则 RAIKUN325 这类账号和 JI-103 creator clip 会混入。FC2 单独保留。
#:
#: 产地判过且不是日本的一概排除。韩国 MIB 与国产厂牌的番号和日本番号同形，下面那几条
#: 发行证据它们全都满足——`B:\MVP\MIB\` 那 381 条里已经有 115 条靠 k-mib 官网刮回来的
#: 厂牌和发行日把自己坐实成了 JAV。空串是「还没判过」，照旧按番号与发行证据收。
JAV_ASSET_PREDICATE = (
    "a.code IS NOT NULL AND a.code<>'' AND is_jav_code(normalise_code_key(a.code)) AND "
    f"{EFFECTIVE_REGION_SQL} IN ('','jp') AND ("
    "upper(trim(a.code)) LIKE 'FC2%' OR COALESCE(trim(a.studio),'')<>'' "
    "OR COALESCE(trim(a.release_date),'')<>'' OR EXISTS("
    "SELECT 1 FROM asset_entity jav_ae JOIN entity jav_e ON jav_e.id=jav_ae.entity_id "
    "WHERE jav_ae.asset_id=a.id AND jav_e.kind IN ('performer','studio','series')))"
)
JAV_ASSET_CLAUSE = "AND " + JAV_ASSET_PREDICATE + " "
#: 筛选项、侧栏读数与顶部三层排掉标「已消失」的行；回收站里的照旧算（`q_facets`、`q_tops`）。
PRESENT_ASSET_CLAUSE = (
    "AND COALESCE(a.disposal,'')<>'vanished' AND NOT peach_is_local_extra(a.name,a.path) "
)


#: 首页的状态筛选（新鲜 / 看过 / 已标记 / 稍后看）。作品列表、顶部三层和筛选面板
#: 必须用同一份口径：否则「已标记」页会列出全库的人物、厂牌和标签，点进去却是空的。
def state_predicate(state: str) -> str:
    """返回这个状态对应的 SQL 谓词（已加括号，不含 `AND`）；未知状态返回空串。"""
    if state == "fresh":
        return "((a.play_count IS NULL OR a.play_count=0) AND a.feedback IS NULL)"
    if state == "played":
        return "(a.play_count > 0)"
    # 统计页「喜欢」「不喜欢」「看过了」三个读数点进来的范围，与 `web_stats` 的消费计数同一判据。
    if state == "liked":
        return (f"(EXISTS(SELECT 1 FROM asset_preference p WHERE p.asset_id=a.id "
                f"AND p.profile_id='{DEFAULT_PROFILE_ID}' AND p.liked=1))")
    if state in ("dislike", "seen"):
        return f"(a.feedback='{state}')"
    if state == "flagged":
        return ("(COALESCE(a.o_count,0)>0 OR EXISTS(SELECT 1 FROM asset_preference p "
                f"WHERE p.asset_id=a.id AND p.profile_id='{DEFAULT_PROFILE_ID}' AND p.liked=1))")
    if state == "later":
        return ("(EXISTS(SELECT 1 FROM watch_queue w WHERE w.asset_id=a.id "
                f"AND w.profile_id='{DEFAULT_PROFILE_ID}'))")
    return ""


def state_clause(state: str) -> str:
    """同一个谓词的 `AND ...` 形式，给拼在 WHERE 后面的查询用。"""
    predicate = state_predicate(state)
    return f"AND {predicate} " if predicate else ""


#: 顶部三层的候选池相对展示位的倍数。严格取前 N 会让这一条永远是同一批人——
#: 「换一批」刷新后上面纹丝不动。放大候选池再按种子确定性抽样，既保持是常见身份，
#: 又能真的换一批。倍数太大就会开始出现只有一两部作品的冷门项。
TOPS_POOL_FACTOR = 4

#: 顶部两排候选池读到的账本表：作品与实体三张、「已标记」读的偏好、「稍后看」读的队列。
TOPS_TABLES = GROUP_TABLES + ("asset", "asset_preference", "watch_queue")


def q_tops(contract: WebContract, n=28, jav=False, seed="", state="", page=0, filters=None):
    """顶部三层用的数据：女优圆头像 / 厂牌 / 内容标签。

    缓存的人物肖像由前端优先使用；缺失时才回退到代表作接触印相裁切。

    `state` 跟作品列表同一份口径：在「已标记」这类页面上，上面这排头像
    只应该出现真的有已标记作品的人，否则点进去是空的。

    `page` 给横滚续接用。第一页那 n 个是从数量前 `n * TOPS_POOL_FACTOR` 里抽的，
    续页要是再回到那一段就会把同一个人给两次，所以那一段归第一页独占，续页从它的
    末尾往后按数量数下去。库里六百多位女优，一排给到头才是「滚到底还能接着滚」。

    两条分组 SQL 的结果只取决于账本与口径，与种子无关：候选池按
    `TOPS_TABLES` 的版本缓存，种子抽样和读目录索引的那几个标志都在缓存之外现做。"""
    state = state if state_predicate(state) else ""
    scope = PRESENT_ASSET_CLAUSE + (JAV_ASSET_CLAUSE if jav else "") + state_clause(state)
    folder_params = []
    if filters and filters.get('folder'):
        conditions, folder_params = catalog_filter(contract, filters)
        scope += ' AND ' + ' AND '.join(conditions)
    tops_assets = "SELECT a.id FROM asset a WHERE a.medium='video' " + scope
    base = (
        "SELECT e.id,e.canonical_name,count(DISTINCT ae.asset_id) n,"
        "(SELECT a2.id FROM asset_entity ae2 JOIN asset a2 ON a2.id=ae2.asset_id "
        " WHERE ae2.entity_id=e.id AND a2.medium='video' AND a2.snapshot_path IS NOT NULL "
        " AND (e.kind<>'performer' OR " + solo_performer_clause("a2.id", "e.id") + ") "
        " ORDER BY (a2.play_count IS NULL),a2.size DESC LIMIT 1) rep "
        "FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
        "WHERE e.kind=? AND ae.asset_id IN (" + tops_assets + ") " +
        "GROUP BY e.id,e.canonical_name ORDER BY n DESC LIMIT ? OFFSET ?"
    )
    first_page_span = n * TOPS_POOL_FACTOR if seed else n

    def read(kind, limit, skip):
        def compute():
            if not (filters and filters.get('folder')) and state != 'trash':
                from .query_index import query_index_for
                ranked = query_index_for(contract).tops_counts_fast(
                    contract, kind=kind, jav=bool(jav), state=state,
                )
                if ranked is not None:
                    page_slice = ranked[skip:skip + limit]
                    if not page_slice:
                        return []
                    rep_sql = (
                        "SELECT a2.id FROM asset_entity ae2 JOIN asset a2 ON a2.id=ae2.asset_id "
                        "WHERE ae2.entity_id=? AND a2.medium='video' AND a2.snapshot_path IS NOT NULL "
                        + ("AND " + solo_performer_clause("a2.id", "?") + " " if kind == "performer" else "")
                        + "ORDER BY (a2.play_count IS NULL),a2.size DESC LIMIT 1"
                    )
                    with contract.read_connection() as c:
                        out_rows = []
                        for eid, cname, cnt in page_slice:
                            rep_params = (eid, eid) if kind == "performer" else (eid,)
                            rep_row = c.execute(rep_sql, rep_params).fetchone()
                            out_rows.append({
                                "id": eid, "k": cname, "n": cnt,
                                "rep": rep_row[0] if rep_row else None,
                            })
                        return out_rows
            with contract.read_connection() as c:
                return [{"id": entity_id, "k": k, "n": cnt, "rep": representative}
                        for entity_id, k, cnt, representative
                        in c.execute(base, (kind, *folder_params, limit, skip))]
        # 目录筛选的条件已在上面按目录索引展开成 SQL，键里带上它，口径就完整了。
        key = repr(("tops-pool", kind, jav, state, scope, tuple(folder_params), limit, skip))
        rows = contract.cached_until_changed(key, compute, tables=TOPS_TABLES)
        # 下面还要往每行补目录索引的标志，不能写进缓存里那一份。
        return [dict(row) for row in rows]

    def pick(kind):
        """按数量取候选池，再按种子确定性抽样。种子为空时退回严格前 N。"""
        if page:
            return read(kind, n, first_page_span + (page - 1) * n)
        pool = read(kind, first_page_span, 0)
        if not seed or len(pool) <= n:
            return pool[:n]
        # 同一个种子必须给出同一批人：翻页和重绘之间不能抖动。
        digest = hashlib.blake2b(f"{seed}:{kind}".encode(), digest_size=8).digest()
        rng = random.Random(int.from_bytes(digest, "big"))
        chosen = rng.sample(pool, n)
        # 抽完仍按数量排序，免得常见身份被排到末尾。
        return sorted(chosen, key=lambda row: -row["n"])

    out = {}
    out["performers"] = pick("performer")
    out["studios"] = pick("studio")
    # 顶栏那排厂牌小圆片据此决定要不要输出 `<img>`：没装标识就直接首字母垫底。
    # 判定在库连接之外做，它读的是目录索引而不是账本。
    for studio in out["studios"]:
        studio["has_logo"] = contract.has_logo(studio["k"])
        studio["logo_version"] = contract.logo_version(studio["k"])
    # 女优那排同理，只是它有两级图：规范实体图优先，取不到才回落到代表作头像。
    # 两级都要标志，否则第一级空着的那些人会各打一个必然 404 的请求再回落。
    # 取景与索引页同一份 sidecar、同一个换算。这排圆框只有 64 px，框越小，同一张图
    # 能无损放大的余量越大，全身站姿照在这里才谈得上看清是谁。
    for performer in out["performers"]:
        performer["has_image"] = contract.has_entity_image("performer", performer["id"])
        performer["image_version"] = contract.entity_image_version("performer", performer["id"])
        performer["avatar_focus"] = contract.avatar_focus("performer", performer["id"])
    # 厂牌那排自己不出头像，但两排的 `rep` 都会进前端的 REP 表，卡片头像回落时读的
    # 就是它——所以两排都得判。
    attach_avatar_availability(contract, out["performers"] + out["studios"])
    return out




#: 筛选项读到的账本表（不含实体范围与搜索词那几条分支，它们不走按版本的缓存）：
#: 作品与实体、标签隐藏偏好与标签实体的别名（`tag_not_hidden`）、「已标记」「稍后看」两种
#: 状态，以及在线卡片的关注标签。
FACETS_TABLES = GROUP_TABLES + ("asset", "entity_alias", "asset_tag_preference", "asset_preference",
                                "watch_queue", "follow_item", "follow_source")


def _release_year_facets(contract, connection, scope, values, state, filters, asset_id):
    """年份选项遵循其它筛选，但不被已选年份收窄。"""
    if filters is not None and asset_id is None:
        conditions, parameters = catalog_filter(contract, {**filters, 'state':state, 'year':''})
        scope += 'AND ' + ' AND '.join(conditions) + ' '
        values = [*values, *parameters]
    unknown = {'label': interface_text.text('server:labels.webCatalog.unknownYear'),
               'label_code': 'labels.webCatalog.unknownYear'}
    return [dict(k=row['k'] or 'none', **({'label': row['k']} if row['k'] else unknown), n=row['n'])
            for row in connection.execute('SELECT '+RELEASE_YEAR_SQL+' AS k,count(*) AS n FROM asset a '
                "WHERE a.medium='video' "+scope+' GROUP BY k ORDER BY k DESC', values)]


def _column_facets(contract, connection, scope, scope_params, column, column_query, column_offset, column_limit):
    """当前范围的分页列选项，按列保留计数、别名和身份展示字段。"""
    if column in CATALOG_DATE_COLUMNS:
        kind, date_expr = CATALOG_RANGE_COLUMNS[column]
        # 按 UTC 年取实际边界，浏览器用界面时区解释跨年时刻。
        year_expr = f"strftime('%Y',{date_expr},'unixepoch')" if kind == "timestamp" else f"strftime('%Y',{date_expr})"
        rows = connection.execute(
            f"SELECT min({date_expr}), max({date_expr}) FROM asset a WHERE a.medium='video' "
            + scope + f" AND {year_expr} IS NOT NULL GROUP BY {year_expr}", scope_params)
        return {"column": column, "date_values": [value for row in rows for value in row]}
    if column in SCALAR_COLUMN_EXPRESSIONS:
        expression = SCALAR_COLUMN_EXPRESSIONS[column]
        rows = list(connection.execute(
            f"SELECT {expression} AS k,count(*) AS n FROM asset a WHERE a.medium='video' " + scope
            + f" AND {expression} LIKE ? GROUP BY k ORDER BY n DESC,k LIMIT ? OFFSET ?",
            [*scope_params, '%' + column_query + '%', column_limit + 1, column_offset]))
        items = [dict(row) for row in rows[:column_limit]]
        return {"column": column, "items": items, "has_more": len(rows) > column_limit,
                "next_offset": column_offset + len(items) if len(rows) > column_limit else None}
    kinds = "'creator','performer'" if column == "people" else "'tag'"
    if column == "tags":
        tag_vis, tag_vis_params = tag_not_hidden_sql(connection, 'ae.asset_id', 'e.normalized_name')
        visible = f"AND {tag_vis} AND " + tag_is_not_a_performer_name('e.normalized_name')
    else:
        visible, tag_vis_params = "", []
    search, search_params = column_search(column_query)
    search = 'AND ' + search if search else ''
    rows = list(connection.execute(
        "SELECT e.id,e.kind,e.canonical_name AS k,count(DISTINCT ae.asset_id) AS n "
        "FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id "
        f"WHERE e.kind IN ({kinds}) {visible} AND ae.asset_id IN ("
        "SELECT a.id FROM asset a WHERE a.medium='video' " + scope + ") " + search + " "
        "GROUP BY e.id,e.kind,e.canonical_name ORDER BY n DESC,e.canonical_name,e.kind,e.id LIMIT ? OFFSET ?",
        [*tag_vis_params, *scope_params, *search_params, column_limit + 1, column_offset]))
    items = [dict(row) for row in rows[:column_limit]]
    if column == 'people':
        attach_entity_aliases(connection, items)
        for item in items:
            item.update(entity_ref(contract, item['kind'], item['id'], item['k']))
        attach_creator_reference_details(contract, [item for item in items if item['kind'] == 'creator'])
    more = len(rows) > column_limit
    return {"column": column, "items": items, "has_more": more,
            "next_offset": column_offset + len(items) if more else None}


def _facet_scope(contract, connection, jav, state, filters, asset_id, scope_kind, scope_name):
    """筛选选项的根范围沿用作品、实体、媒体库与可见性约束。"""
    scope = (PRESENT_ASSET_CLAUSE + (JAV_ASSET_CLAUSE if jav else "")
             + state_clause(state))
    scope_params: list[object] = []
    if filters and filters.get("library") and asset_id is None:
        library_clause, library_params = media_libraries.predicate(settings_file.active(), filters["library"])
        scope += "AND " + library_clause + " "
        scope_params.extend(library_params)
    elif asset_id is None and not (scope_kind or scope_name) and state != "trash":
        library_clause, library_params = catalog_root_predicate(contract)
        scope += "AND " + library_clause + " "
        scope_params.extend(library_params)
    if asset_id is not None:
        scope += "AND a.id=? "
        scope_params.append(int(asset_id))
    elif scope_kind or scope_name:
        if (scope_kind not in {"creator", "performer", "studio", "series", "agency", "tag"}
                or not scope_name):
            raise ValueError("invalid facet scope")
        clause, values = _entity_asset_filter(connection, scope_kind, scope_name)
        scope += "AND " + clause + " "
        scope_params.extend(values)
    return scope, scope_params


def _populate_entity_and_follow_facets(
    contract: WebContract, out: dict, by_kind: dict[str, list[dict]], saved: list[dict],
) -> None:
    """将按类型汇总的创作者/标签/演员分面与已保存追更标签统一写入结果字典。"""
    out["creators"] = by_kind["creator"][:60]
    classified = [
        dict(r, cat=tag_cat(r["k"]))
        for r in by_kind["tag"][:400]
        if r["k"] not in LENGTH_TAGS
    ]
    out["tags"] = [r for r in classified if r["cat"] != "meta"][:200]
    out["tech"] = [r for r in classified if r["cat"] == "meta"][:16]
    out["tagperformers"] = by_kind["performer"][:20]
    attach_saved_follow_cards(contract, saved)
    follow_counts: dict[str, int] = {}
    for item in saved:
        for tag in set(item.get("follow_tags", [])):
            follow_counts[tag] = follow_counts.get(tag, 0) + 1
    out["follow_tags"] = [
        {"k": tag, "n": count}
        for tag, count in sorted(follow_counts.items(), key=lambda row: (-row[1], row[0]))[:30]
    ]


def _q_facets_from_index(contract: WebContract, jav: bool, state: str, filters: dict | None) -> dict | None:
    """无实体/单作品 scope 时走侧库单遍聚合 + 倒排计数。"""
    from .query_index import query_index_for

    qidx = query_index_for(contract)
    fast = qidx.query_facets_fast(contract, jav=bool(jav), state=state, filters=filters)
    if fast is None:
        return None
    with contract.read_connection() as c:
        hidden_state = _hidden_tag_state(c)
        if hidden_state is not None:
            hidden_names, has_asset_hidden = hidden_state
            hidden_pairs = (
                {
                    (int(r[0]), str(r[1]))
                    for r in c.execute(
                        "SELECT asset_id, normalized_tag FROM asset_tag_preference "
                        "WHERE profile_id=? AND hidden=1",
                        (DEFAULT_PROFILE_ID,),
                    )
                }
                if has_asset_hidden else None
            )
        else:
            hidden_names, hidden_pairs = frozenset(), None
    by_kind = qidx.entity_facets_from_matched(
        contract,
        fast["matched_ids"],
        hidden_names=frozenset(hidden_names),
        hidden_asset_tags=hidden_pairs,
    )
    if by_kind is None:
        return None
    unknown = {'label': interface_text.text('server:labels.webCatalog.unknownYear'),
               'label_code': 'labels.webCatalog.unknownYear'}
    out = {
        "locations": fast["locations"],
        "years": [
            dict(k=yr or "none", **({"label": yr} if yr else unknown), n=cnt)
            for yr, cnt in fast["years_raw"]
        ],
        "orientations": fast["orientations"],
        "regions": region_facet_rows(fast["regions_raw"]),
        "stats": fast["stats"],
    }
    saved = [{"id": aid, "location": "online"} for aid in fast["online_ids"]]
    _populate_entity_and_follow_facets(contract, out, by_kind, saved)
    return out


def q_facets(
    contract: WebContract,
    jav: bool = False,
    scope_kind: str = "",
    scope_name: str = "",
    asset_id: int | None = None,
    state: str = "",
    filters: dict | None = None,
    column: str = "",
    column_query: str = "",
    column_offset: int = 0,
    column_limit: int = 24,
):
    """返回当前浏览集合真正存在的筛选项。

    首页不带 scope，维持全库口径；实体资料页按规范实体收窄，详情页按单个作品收窄。
    筛选项必须来自和作品列表相同的规范关系，不能让前端拿全库 facets 猜当前页面。
    回收站里的作品照旧算进筛选项；标「已消失」的不算，它们不在任何列表里（ADR-0087）。
    """
    if column not in {"", "people", "tags", *SCALAR_COLUMN_EXPRESSIONS, *CATALOG_DATE_COLUMNS}:
        raise ValueError("invalid facet column")
    if not column and asset_id is None and not (scope_kind or scope_name) and state != "trash":
        fast_out = _q_facets_from_index(contract, bool(jav), state, filters)
        if fast_out is not None:
            return fast_out
    with contract.read_connection() as c:
        scope, scope_params = _facet_scope(contract, c, jav, state, filters, asset_id, scope_kind, scope_name)
        out = {}
        if not column:
            out["locations"] = [dict(r) for r in c.execute(
                "SELECT a.location AS k, count(*) AS n, "
                "SUM(CASE WHEN a.play_count>0 THEN 1 ELSE 0 END) AS played "
                "FROM asset a WHERE a.medium='video' " + scope +
                "GROUP BY a.location ORDER BY n DESC", scope_params)]
            out['years'] = _release_year_facets(contract, c, scope, scope_params, state, filters, asset_id)
        if filters is not None and asset_id is None:
            # 去掉与 `_facet_scope` 重复的无参根谓词（如 `JAV_ASSET_PREDICATE`、`state_predicate`），
            # 避免每行二次评估昂贵的 UDF；带参谓词原样保留确保占位符个数严格一致。
            conditions, parameters = catalog_filter(contract, {**filters, "state": state})
            deduped = [cond for cond in conditions if "?" in cond or cond not in scope]
            if deduped:
                scope += "AND " + " AND ".join(deduped) + " "
                scope_params.extend(parameters)
        if column:
            return _column_facets(contract, c, scope, scope_params, column, column_query, column_offset, column_limit)
        out["orientations"] = [dict(r) for r in c.execute(
            "SELECT a.ctx_orient AS k,count(*) AS n FROM asset a "
            "WHERE a.medium='video' AND a.ctx_orient IS NOT NULL AND a.ctx_orient<>'' " + scope +
            "GROUP BY a.ctx_orient ORDER BY n DESC", scope_params)]
        # 产地只物化一次再按 k 分组，避免 GROUP BY k 把 EFFECTIVE_REGION_SQL 重复算两遍；
        # 同时把实体级产地预先汇总成小表 LEFT JOIN，免去每条视频各查一次 asset_entity。
        out["regions"] = region_facet_rows(c.execute(
            "WITH entity_regions AS MATERIALIZED ("
            "SELECT ae.asset_id, COALESCE("
            "MIN(CASE WHEN e.kind='studio' THEN NULLIF(trim(COALESCE(e.region,'')),'') END),"
            "MIN(CASE WHEN e.kind='creator' THEN NULLIF(trim(COALESCE(e.region,'')),'') END)"
            ") AS region "
            "FROM entity e JOIN asset_entity ae ON ae.entity_id=e.id "
            "WHERE e.kind IN ('studio','creator') AND NULLIF(trim(COALESCE(e.region,'')),'') IS NOT NULL "
            "GROUP BY ae.asset_id), "
            "resolved AS MATERIALIZED ("
            "SELECT COALESCE(NULLIF(trim(COALESCE(a.region,'')),''), er.region, infer_region(a.code,a.name), '') AS k "
            "FROM asset a LEFT JOIN entity_regions er ON er.asset_id=a.id "
            "WHERE a.medium='video' " + scope + ") "
            "SELECT k, count(*) AS n FROM resolved GROUP BY k ORDER BY n DESC, k",
            scope_params))
        # 物化当前命中的资产 id，一次连接汇总 creator / tag / performer 三个维度的计数，
        # 把原先三次 `asset` + `asset_entity` 全扫合并为一次。
        tag_vis, tag_vis_params = tag_not_hidden_sql(c, 'ae.asset_id', 'e.normalized_name')
        entity_facet_rows = c.execute(
            "WITH matched(id) AS MATERIALIZED ("
            "SELECT a.id FROM asset a WHERE a.medium='video' " + scope + ") "
            "SELECT e.kind, e.canonical_name AS k, count(DISTINCT ae.asset_id) AS n "
            "FROM matched m "
            "JOIN asset_entity ae ON ae.asset_id=m.id "
            "JOIN entity e ON e.id=ae.entity_id "
            "WHERE e.kind IN ('creator','tag','performer') "
            f"AND (e.kind<>'tag' OR ({tag_vis} AND "
            + tag_is_not_a_performer_name("e.normalized_name") + ")) "
            "GROUP BY e.id, e.kind, e.canonical_name",
            [*scope_params, *tag_vis_params]).fetchall()
        by_kind: dict[str, list[dict]] = {'creator': [], 'tag': [], 'performer': []}
        for row in entity_facet_rows:
            by_kind[row['kind']].append({'k': row['k'], 'n': row['n']})
        for bucket in by_kind.values():
            bucket.sort(key=lambda item: -item['n'])
        st = c.execute(
            "SELECT count(*) total, COALESCE(sum(size),0) bytes, "
            "SUM(CASE WHEN duration IS NOT NULL THEN 1 ELSE 0 END) duration, "
            "SUM(CASE WHEN play_count>0 THEN 1 ELSE 0 END) played, "
            "SUM(CASE WHEN COALESCE(o_count,0)>0 OR a.id IN ("
            f"SELECT p.asset_id FROM asset_preference p WHERE p.profile_id='{DEFAULT_PROFILE_ID}' AND p.liked=1"
            ") THEN 1 ELSE 0 END) flagged, "
            "SUM(a.id IN ("
            "SELECT ae.asset_id FROM asset_entity ae JOIN entity e ON e.id=ae.entity_id WHERE e.kind='creator'"
            ")) attributed "
            "FROM asset a WHERE a.medium='video' AND a.disposal IS NULL "
            + scope, scope_params).fetchone()
        out["stats"] = dict(st)
        saved = [dict(row) for row in c.execute(
            "SELECT a.id,a.location FROM asset a WHERE a.medium='video' "
            "AND a.location='online' " + scope, scope_params)]
    _populate_entity_and_follow_facets(contract, out, by_kind, saved)
    return out

# ────────────────────────────── 写入 ──────────────────────────────

def w_item_tag(contract: WebContract, body):
    """新增或隐藏单条资源标签；隐藏不销毁刮削/识别来源证据。"""
    contract.cache_bust()
    aid = int(body["id"])
    operation = str(body.get("operation", "")).strip()
    # 事务边界只有一个入口：write_transaction 自己取 database.write_lock 并在异常时回滚。
    # 这里不手取那把锁再手动 commit/close：任何 execute 抛出都会漏掉回滚和关闭。
    # 那把锁不可重入，所以外层不能再套一个取同一把锁的 with，否则自死锁。
    with contract.write_transaction() as c:
        tag = write_item_tag(c, aid, operation, str(body.get("tag", "")))
    return {"ok": True, "operation": operation, "tag": tag,
            "tags": [item["k"] for item in q_item(contract, aid)["tags"]]}


def write_item_tag(c, aid: int, operation: str, raw: str, *, ai_review: dict | None = None) -> str:
    """在调用方的事务里给一部片加一个标签或隐藏一个标签，返回落下的规范名。

    编辑框一次保存里的标签增删也走这里，与单条接口是同一套判据。
    """
    tag = str(raw or "").strip()
    if operation not in {"add", "remove"}:
        raise ValueError("operation must be add or remove")
    if not tag or len(tag) > 80 or is_performer_marker(tag):
        raise ValueError("tag must be 1 to 80 characters and cannot be a performer marker")
    if operation == "add":
        canonical = current_tags([tag])
        if not canonical:
            raise UserValueError("api.catalog.tagNotInVocabulary")
        tag = canonical[0]
    normalized = normalize_entity_name(tag)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if not c.execute("SELECT 1 FROM asset WHERE id=?", (aid,)).fetchone():
        raise ValueError("asset not found")
    from .entities import _ingest_name_id
    identity = _ingest_name_id(c, 'tag', canonical_tag_name(tag))
    if identity is not None:
        tag = c.execute('SELECT canonical_name FROM entity WHERE id=?', (identity,)).fetchone()[0]
        normalized = normalize_entity_name(tag)
    if operation == "remove":
        c.execute(
            "INSERT INTO asset_tag_preference(profile_id,asset_id,normalized_tag,hidden,updated_at) "
            f"VALUES('{DEFAULT_PROFILE_ID}',?,?,1,?) ON CONFLICT(profile_id,asset_id,normalized_tag) "
            "DO UPDATE SET hidden=1,updated_at=excluded.updated_at",
            (aid, normalized, stamp),
        )
    else:
        c.execute(
            f"DELETE FROM asset_tag_preference WHERE profile_id='{DEFAULT_PROFILE_ID}' "
            "AND asset_id=? AND normalized_tag=?", (aid, normalized),
        )
        c.execute(
            "INSERT OR IGNORE INTO asset_tag(asset_id,tag,confidence,source) "
            "VALUES(?,?,1.0,'web-user')", (aid, tag),
        )
        entity_id = upsert_asset_entity(
            c, kind="tag", name=tag, asset_id=aid, role="tag",
            source="web-user", confidence=1.0,
            metadata={"profile_id": DEFAULT_PROFILE_ID}, now=stamp,
        )
        if ai_review is not None:
            c.execute("UPDATE asset_entity SET metadata_json=json_set(metadata_json,'$.ai_review',json(?)) "
                      "WHERE asset_id=? AND entity_id=? AND role='tag' AND source='web-user'",
                      (json.dumps(ai_review, ensure_ascii=False), aid, entity_id))
    return tag


from . import query_index as _query_index  # noqa: E402

_query_index.register_catalog_hooks(
    group_inputs=lambda c: group_inputs(c),
    derive_work_group_ids=lambda c, allow_stale=False: derive_work_group_ids(c, allow_stale=allow_stale),
    catalog_root_predicate=lambda c: catalog_root_predicate(c),
)
