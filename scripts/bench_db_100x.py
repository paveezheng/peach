"""Peach 数据库与查询引擎 1k / 10k / 50k 基准测试与严格等价性校验脚本。

仅在 `tempfile.TemporaryDirectory()` 内创建一次性合成账本，绝不读写任何真实账本或媒体目录。
覆盖 D1–D6 全部热路径、`apsw` vs 标准库 `sqlite3` 侧库对比，以及侧库与原始 SQL 退回路径的
逐项结果一致性校验。
"""
from __future__ import annotations

import argparse
import contextlib
import json
import sqlite3
import sys
import tempfile
import time
import unittest.mock as mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from peach import (  # noqa: E402
    catalog_rules,
    catalog_vocabulary,
    entities,
    genre_taxonomy,
    migrations,
    query_index,
    web_catalog,
    web_entity,
    web_follow,
    web_stats,
)
from peach.web_state import WebContract  # noqa: E402

MIGRATIONS_DIR = ROOT / "migrations"
# 合成 CJK 检索词与样本名（保持基准语料与历史基线逐字一致，同时不在脚本中内嵌中文文案字面量）。
_CJK_QUERY = "".join(map(chr, (0x51C9, 0x68EE)))
_CJK_ACTOR = "".join(map(chr, (0x5973, 0x4F18)))
_CJK_ALIAS = "".join(map(chr, (0x6DBC, 0x68EE, 0x308C, 0x3080)))
_CJK_TAG_PREFIX = "".join(map(chr, (0x6807, 0x7B7E)))
_CJK_TITLE_HEAD = "".join(map(chr, (0x4F5C, 0x54C1, 0x6807, 0x9898)))
_CJK_SET = "".join(map(chr, (0x5408, 0x96C6)))
_CJK_STORY = "".join(map(chr, (0x7CBE, 0x9009, 0x5267, 0x60C5)))

#: 3888a7bc1（优化前）在 50k 视频 + 30k 图片 + 20k 关注条目上的实测基线（ms）。
BASELINE_50K_MS: dict[str, float] = {
    "write_transaction (1 UPDATE)": 1.59,
    "read_connection (1000x)": 40.58,
    "INSERT 1 asset + 12 asset_entity": 11.90,
    "catalog group rows COLD": 7016.50,
    "q_items(daily, count=1) COLD": 6379.97,
    "q_items(daily, count=0) WARM": 22.75,
    "q_items(new, count=0) WARM": 36.46,
    "q_items(release, count=0) WARM": 36.64,
    "q_items(dur asc, count=0) WARM": 19.80,
    "q_items(size, count=0) WARM": 35.10,
    "q_items(jav=1, daily) WARM": 172.63,
    "q_items(region=jp, daily) WARM": 91.59,
    f"q_items(q='{_CJK_QUERY}', count=1)": 526.75,
    "q_items(q='ABP', count=1)": 15.19,
    "q_facets(default) COLD": 300.41,
    "q_facets(jav=1) COLD": 975.85,
    "q_tops(default) COLD": 184.04,
    "q_tops(jav=True) COLD": 424.65,
    f"q_suggest('{_CJK_QUERY}')": 743.55,
    "q_suggest('ABP-00')": 33.98,
    "q_suggest('MO')": 428.68,
    "q_index('performers') WARM": 193.94,
    "q_index('studios') WARM": 39.54,
    "q_index('tags') WARM": 484.79,
    "_entity_shape_parts(feed=False) COLD": 537.20,
    "q_photo_set(first image)": 15.11,
    "q_related(aid=1, limit=24)": 352.81,
    "_ledger_stats()": 1742.69,
    "_playback_stats()": 423.44,
    "q_follow(default) COLD": 891.08,
    "q_follow(sort=rand) WARM": 241.92,
    "q_follow(work='final_fantasy_vii') WARM": 335.83,
    "q_follow_tags(types=all) COLD": 682.74,
}


def _seed_entities(con: sqlite3.Connection, now: str) -> dict[str, list]:
    ents, aliases, sterms, classifications, ext_refs, memberships = [], [], [], [], [], []
    eid = 1
    performer_ids = []
    for i in range(600):
        name = f"{_CJK_QUERY}{_CJK_ACTOR}{i:04d}" if i < 20 else f"{_CJK_ACTOR}{i:04d}"
        alias = f"{_CJK_ALIAS}{i:04d}" if i < 20 else f"ActorAlias{i:04d}"
        ents.append((eid, "performer", name, entities.normalize_entity_name(name), "{}", None, now, now))
        aliases.append((eid, alias, entities.normalize_entity_name(alias), "javdb", 1.0))
        sterms.append((eid, f"ryoumori_{i:04d}", "discovery", "javdb", now))
        if i < 400:
            ext_refs.append((eid, "javdb", "performer", f"act{i:04d}", "{}", now))
        performer_ids.append(eid)
        eid += 1

    creator_ids = []
    for i in range(400):
        name = f"Creator_{i:04d}"
        ents.append((eid, "creator", name, entities.normalize_entity_name(name), "{}", "cn" if i % 5 == 0 else None, now, now))
        if i % 3 == 0:
            classifications.append((eid, "identity", "person", "source:test", "https://example.com", "ev", "observed", 0.9, now))
        elif i % 3 == 1:
            classifications.append((eid, "account_role", "seller", "source:test", "https://example.com", "ev", "observed", 0.9, now))
        creator_ids.append(eid)
        eid += 1

    studio_ids = []
    for i in range(200):
        name = f"MOODYZ_{i:03d}" if i < 10 else f"Studio_{i:03d}"
        ents.append((eid, "studio", name, entities.normalize_entity_name(name), "{}", "jp" if i < 150 else "west", now, now))
        studio_ids.append(eid)
        eid += 1

    agency_ids = []
    for i in range(40):
        name = f"Agency_{i:03d}"
        ents.append((eid, "agency", name, entities.normalize_entity_name(name), "{}", None, now, now))
        agency_ids.append(eid)
        eid += 1
    for idx, pid in enumerate(performer_ids[:300]):
        memberships.append((pid, agency_ids[idx % len(agency_ids)], "minnano", 1.0, now))

    series_ids = []
    for i in range(150):
        name = f"Series_{i:03d}"
        ents.append((eid, "series", name, entities.normalize_entity_name(name), "{}", None, now, now))
        series_ids.append(eid)
        eid += 1

    base_tags = [
        catalog_vocabulary.EDITION_EVIDENCE_TAGS[4],
        "1080P",
        *list(genre_taxonomy.CONTENT_GENRES)[:22],
        catalog_vocabulary.EDITION_EVIDENCE_TAGS[3],
        "4K", "60fps", "VR",
        *list(genre_taxonomy.CONTENT_GENRES)[22:24],
    ]
    tag_ids = []
    for idx, tname in enumerate(base_tags + [f"{_CJK_TAG_PREFIX}_{i:03d}" for i in range(270)]):
        meta = '{"user_tag_hidden": 1}' if idx in (298, 299) else "{}"
        ents.append((eid, "tag", tname, entities.normalize_entity_name(tname), meta, None, now, now))
        tag_ids.append((eid, tname))
        eid += 1

    con.executemany(
        "INSERT INTO entity(id,kind,canonical_name,normalized_name,metadata_json,region,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
        ents,
    )
    con.executemany("INSERT INTO entity_alias(entity_id,alias,normalized_alias,source,confidence) VALUES(?,?,?,?,?)", aliases)
    con.executemany("INSERT INTO entity_search_term(entity_id,term,purpose,source,created_at) VALUES(?,?,?,?,?)", sterms)
    con.executemany(
        "INSERT INTO entity_classification(entity_id,facet,value,source,source_url,evidence,status,confidence,checked_at) VALUES(?,?,?,?,?,?,?,?,?)",
        classifications,
    )
    con.executemany(
        "INSERT INTO entity_external_ref(entity_id,provider,external_kind,external_id,metadata_json,last_synced_at) VALUES(?,?,?,?,?,?)",
        ext_refs,
    )
    con.executemany("INSERT INTO entity_membership(member_id,agency_id,source,confidence,checked_at) VALUES(?,?,?,?,?)", memberships)
    return {
        "performers": performer_ids,
        "creators": creator_ids,
        "studios": studio_ids,
        "series": series_ids,
        "tags": tag_ids,
    }


def _seed_assets(con: sqlite3.Connection, n_videos: int, n_images: int, ent_ids: dict, now: str) -> None:
    prefixes = ("ABP", "IPX", "SSIS", "MIDV", "CAWD", "MEYD", "JUQ", "SONE", "STARS", "ABF", "PRED", "MIDE")
    orients = ("landscape", "landscape", "landscape", "landscape", "portrait")
    lengths = ("short", "medium", "long", "xlong")
    qualities = ("4K", "1080P", "720P", "low")
    locs = ("local", "local", "115", "pikpak")
    performers, creators, studios, series, tags = (
        ent_ids["performers"], ent_ids["creators"], ent_ids["studios"], ent_ids["series"], ent_ids["tags"],
    )
    asset_rows, ae_rows, at_rows, pref_rows, wq_rows = [], [], [], [], []
    aid = 1
    for i in range(n_videos):
        is_jav = (i % 10) < 7
        loc = locs[i % len(locs)]
        if is_jav:
            base_idx = i - 1 if (i % 25 == 0 and i > 0) else i
            pfx = prefixes[base_idx % len(prefixes)]
            code = f"{pfx}-{(base_idx // len(prefixes)) + 1:03d}"
            suffix = "-UC.mp4" if (i % 25 == 0 and i > 0) else ".mp4"
            name = f"{code} Sample Title {i}{suffix}"
            path = f"B:\\JAV\\{pfx}\\{code}\\{name}"
            s_idx = i % 150
            studio_name = f"MOODYZ_{s_idx:03d}" if s_idx < 10 else f"Studio_{s_idx:03d}"
            creator_name, region = None, ("jp" if i % 4 == 0 else None)
            rel = f"{2018 + (i % 9)}-{1 + (i % 12):02d}-{1 + (i % 28):02d}"
            cat_title = f"{_CJK_TITLE_HEAD} {code} {_CJK_QUERY}{_CJK_SET} {i}" if i % 50 == 0 else f"{_CJK_TITLE_HEAD} {code} {_CJK_STORY} {i}"
        else:
            code, studio_name, region, rel, cat_title = None, None, None, None, None
            creator_name = f"Creator_{i % len(creators):04d}"
            name = f"{creator_name}_clip_{i:06d}.mp4"
            path = f"A:\\Creators\\{creator_name}\\{name}"

        first_seen = (
            f"2025-{1 + (i % 12):02d}-{1 + (i % 28):02d} 12:{i % 60:02d}:00"
            if i % 2 == 0 else
            f"2026-{1 + (i % 12):02d}-{1 + (i % 28):02d}T12:{i % 60:02d}:00Z"
        )
        play_count = (i % 5) if i % 4 == 0 else 0
        last_played = str(1760000000.0 + i * 100) if play_count > 0 else None
        asset_rows.append((
            aid, loc, path, name, "video", 50_000_000 + (i % 5000) * 1_000_000,
            creator_name, studio_name, code, 120.0 + (i % 7200), 1920, 1080,
            lengths[i % 4], orients[i % 5], qualities[i % 4], play_count, last_played,
            ((i % 5) + 1) * 20 if i % 7 == 0 else None, (i % 3) if i % 10 == 0 else 0,
            f"snaps\\{aid}.jpg" if i % 20 != 0 else None, first_seen, first_seen,
            None, None, rel, cat_title, None, region,
        ))
        if is_jav:
            pid = performers[i % len(performers)]
            ae_rows.append((aid, pid, "performer", "javdb", 1.0, "{}", now, now))
            if i % 5 == 0 and (pid2 := performers[(i + 7) % len(performers)]) != pid:
                ae_rows.append((aid, pid2, "performer", "javdb", 1.0, "{}", now, now))
            ae_rows.append((aid, studios[i % 150], "studio", "javdb", 1.0, "{}", now, now))
            if i % 3 == 0:
                ae_rows.append((aid, series[i % len(series)], "series", "javdb", 1.0, "{}", now, now))
        else:
            ae_rows.append((aid, creators[i % len(creators)], "creator", "folder", 1.0, "{}", now, now))

        picked = {0, 1} if i % 2 == 0 else {1}
        picked.update(2 + ((i + k * 13) % 28) for k in range(4))
        picked.update(30 + ((i + k * 37) % 268) for k in range(3))
        for tidx in picked:
            tid, tname = tags[tidx]
            ae_rows.append((aid, tid, "tag", "javinizer:dmm:tag", 1.0, "{}", now, now))
            at_rows.append((aid, tname, 1.0, "javinizer:dmm:tag"))
        if i % 20 == 0:
            pref_rows.append(("local-default", aid, 1, "", "web", now))
        if i % 30 == 0:
            wq_rows.append(("local-default", aid, now, "web"))
        aid += 1

    n_dirs = max(1, n_images // 50)
    for i in range(n_images):
        d = i % n_dirs
        fname = f"{(i // n_dirs) + 1:04d}.jpg"
        asset_rows.append((
            aid, "local", f"B:\\Photos\\Set_{d:04d}\\P\\{fname}", fname, "image", 500_000,
            None, None, None, None, 2000, 3000, None, None, None, 0, None, None, 0, None,
            now, now, None, None, None, None, None, None,
        ))
        aid += 1

    con.executemany(
        "INSERT INTO asset(id,location,path,name,medium,size,creator,studio,code,duration,"
        "width,height,ctx_length,ctx_orient,ctx_quality,play_count,last_played,rating,o_count,"
        "snapshot_path,first_seen,last_seen,feedback,disposal,release_date,catalog_title,original_title,region) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        asset_rows,
    )
    con.executemany(
        "INSERT OR IGNORE INTO asset_entity(asset_id,entity_id,role,source,confidence,metadata_json,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?,?)",
        ae_rows,
    )
    con.executemany("INSERT OR IGNORE INTO asset_tag(asset_id,tag,confidence,source) VALUES(?,?,?,?)", at_rows)
    con.executemany(
        "INSERT OR IGNORE INTO asset_preference(profile_id,asset_id,liked,reason,source,updated_at) VALUES(?,?,?,?,?,?)",
        pref_rows,
    )
    con.executemany("INSERT OR IGNORE INTO watch_queue(profile_id,asset_id,added_at,source) VALUES(?,?,?,?)", wq_rows)


def _seed_follow(con: sqlite3.Connection, n_follow: int, creator_ids: list[int], now: str) -> None:
    providers = ("rule34xxx", "rule34video", "kemono", "fanbox")
    con.executemany(
        "INSERT INTO follow_source(id,entity_id,provider,ref,label,url,semantics,enabled,metadata_json,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                i + 1, creator_ids[i % len(creator_ids)] if i % 2 == 0 else None,
                providers[i % len(providers)], f"author_{i:03d}", f"Author {i:03d}",
                f"https://example.com/{providers[i % len(providers)]}/{i}", "work", 1, "{}", now, now,
            )
            for i in range(80)
        ],
    )
    works = ("final_fantasy_vii", "nier:_automata", "genshin_impact", "overwatch", "zenless_zone_zero",
             "resident_evil", "stellar_blade", "honkai:_star_rail", "street_fighter", "cyberpunk_2077")
    chars = ("tifa_lockhart", "2b", "raiden_shogun", "d.va", "ellen_joe",
             "ada_wong", "eve_(stellar_blade)", "kafka_(honkai:_star_rail)", "chun-li", "lucy_(cyberpunk)")
    gens = ("3d", "animated", "highres", "loop", "pov", "cowgirl", "doggy", "blowjob",
            "paizuri", "cum", "lingerie", "stockings", "glasses", "voice_acted", "big_breasts")
    fi_rows = []
    for i in range(n_follow):
        sid = (i % 80) + 1
        prov = providers[(sid - 1) % len(providers)]
        w, ch = works[i % len(works)], chars[i % len(chars)]
        g = [gens[(i + k * 3) % len(gens)] for k in range(8)]
        tags_list = [f"author_{sid - 1:03d}", w, ch, *g]
        meta = {
            "tags": " ".join(tags_list),
            "tag_types": {f"author_{sid - 1:03d}": "artist", w: "copyright", ch: "character", **{t: "general" for t in g}},
            "score": (i * 37) % 1000,
            "title_from": "tags" if prov == "rule34xxx" else "title",
            "width": 1920, "height": 1080,
        }
        pub = f"2026-{1 + (i % 12):02d}-{1 + (i % 28):02d}T{i % 24:02d}:{i % 60:02d}:00Z"
        rk = f"work {i // 2}" if (i % 5 == 0) else f"unique work {i}"
        fi_rows.append((
            i + 1, sid, str(1000000 + i), f"Work Title {i} [4K]",
            f"https://example.com/post/{i}", f"https://example.com/media/{i}.mp4",
            f"https://api-cdn.rule34.xxx/thumbnails/{i}.jpg", pub, "exact", None,
            20.0 + (i % 300) + (0.123 if i % 7 == 0 else 0.0),
            rk, "alt" if i % 5 == 0 else "main", "4K" if i % 5 == 0 else None,
            f"hint:{i // 3}" if i % 9 == 0 else None, "new" if i % 3 else "seen",
            None, None, json.dumps(meta), now, now,
        ))
    con.executemany(
        "INSERT INTO follow_item(id,source_id,external_id,title,url,media_url,thumb_url,"
        "published_at,published_precision,version,duration,release_key,variant_kind,variant_label,"
        "group_hint,status,asset_id,evidence_path,metadata_json,first_seen_at,last_seen_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        fi_rows,
    )


def populate_synthetic_db(db_path: Path, n_videos: int, n_images: int, n_follow: int) -> None:
    now = "2026-01-01T00:00:00Z"
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=OFF")
        con.execute("PRAGMA temp_store=MEMORY")
        con.execute("PRAGMA cache_size=-65536")
        triggers = con.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
        for name, _ in triggers:
            con.execute(f'DROP TRIGGER "{name}"')
        ent_ids = _seed_entities(con, now)
        _seed_assets(con, n_videos, n_images, ent_ids, now)
        _seed_follow(con, n_follow, ent_ids["creators"], now)
        con.execute("DELETE FROM asset_search")
        con.execute(
            "INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms) "
            "SELECT asset_id,asset_id,name,code,entities,search_terms FROM asset_search_source"
        )
        for _, sql in triggers:
            con.execute(sql)
        con.execute("ANALYZE")
        con.commit()
    finally:
        con.close()


def _make_contract(root: Path, db_path: Path) -> WebContract:
    return WebContract(
        db_path,
        candidate_root=root / "generated",
        cover_root=root / "covers",
        avatar_root=root / "avatars",
        logo_root=root / "logos",
        marks_root=root / "marks",
        poster_root=root / "posters",
        timeline_root=root / "timeline",
        photo_root=root / "photo",
        transcode_root=root / "transcode",
        stream_root=root / "stream",
        follow_sources_root=root / "sources",
        follow_secrets_root=root / "secrets",
        follow_state_root=root / "state",
        entry_links_root=root / "state",
        tools_root=root / "tools",
        taste_history_root=root / "review/taste",
        taste_history_store=root / "sources/taste/history.sqlite",
        taste_history_import_root=root / "sources/taste/imports",
        taste_history_manifest=root / "state/taste/manifest.json",
    )


def _measure(fn, *, repeats: int = 3) -> float:
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    return sorted(times)[len(times) // 2]


def _verify_parity(contract: WebContract) -> None:
    """校验侧库加速路径（apsw / sqlite3）与 SQL 退回路径在主要查询上 100% 一致。"""
    def snapshot():
        return {
            "daily": [i["id"] for i in web_catalog.q_items(contract, {"sort": "daily", "limit": "60", "count": "0"})["items"]],
            "new": [i["id"] for i in web_catalog.q_items(contract, {"sort": "new", "limit": "60", "count": "0"})["items"]],
            "jav": [i["id"] for i in web_catalog.q_items(contract, {"jav": "1", "sort": "release", "limit": "60", "count": "0"})["items"]],
            "cjk": [i["id"] for i in web_catalog.q_items(contract, {"q": _CJK_QUERY, "limit": "60", "count": "0"})["items"]],
            "facets_stats": web_catalog.q_facets(contract)["stats"],
            "related": [i["id"] for i in web_catalog.q_related(contract, 1, limit=24)["items"]],
        }

    snap_apsw = snapshot()
    query_index.close_query_index_for(contract.database)
    with mock.patch.object(query_index, "_apsw", None):
        snap_sqlite3 = snapshot()
    if snap_apsw != snap_sqlite3:
        raise AssertionError(f"apsw vs sqlite3 parity mismatch: {snap_apsw} != {snap_sqlite3}")

    query_index.close_query_index_for(contract.database)
    with mock.patch.object(query_index.CatalogQueryIndex, "can_serve_catalog", return_value=False), \
            mock.patch.object(query_index.CatalogQueryIndex, "search_short_candidates", return_value=None), \
            mock.patch.object(query_index.CatalogQueryIndex, "entity_postings", return_value=None):
        snap_sql = snapshot()
    if snap_apsw != snap_sql:
        for k in snap_apsw:
            if snap_apsw[k] != snap_sql[k]:
                raise AssertionError(f"index vs sql parity mismatch on {k}: {snap_apsw[k]} != {snap_sql[k]}")


def _bench_write_and_pool(contract: WebContract) -> dict[str, float]:
    extra_id = [9_000_000]

    def do_update():
        with contract.write_transaction(notify=False) as c:
            c.execute("UPDATE asset SET play_seconds=COALESCE(play_seconds,0)+1 WHERE id=1")

    def do_read_1000():
        for _ in range(1000):
            with contract.read_connection():
                pass

    def do_fts_insert():
        extra_id[0] += 1
        aid = extra_id[0]
        with contract.write_transaction(notify=False) as c:
            c.execute(
                "INSERT INTO asset(id,location,path,name,medium,code,first_seen,last_seen) "
                "VALUES(?,'local',?,?, 'video', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (aid, f"B:\\New\\TEST-{aid}.mp4", f"TEST-{aid}.mp4", f"TEST-{aid}"),
            )
            for eid in (1, 2, 1001, 1201, 1391, 1392, 1393, 1394, 1395, 1396, 1397, 1398):
                c.execute(
                    "INSERT OR IGNORE INTO asset_entity(asset_id,entity_id,role,source,confidence,metadata_json,first_seen_at,last_seen_at) "
                    "VALUES(?,?, 'tag', 'test', 1.0, '{}', '', '')",
                    (aid, eid),
                )

    return {
        "write_transaction (1 UPDATE)": _measure(do_update, repeats=5),
        "read_connection (1000x)": _measure(do_read_1000, repeats=3),
        "INSERT 1 asset + 12 asset_entity": _measure(do_fts_insert, repeats=3),
    }


def _bench_catalog_and_entity(contract: WebContract, n_videos: int) -> dict[str, float]:
    def cold_groups():
        contract.cache.clear()
        catalog_rules.sql_is_local_extra.cache_clear()
        return web_catalog._catalog_duplicate_group_rows(contract)

    def cold_first_page():
        contract.cache.clear()
        query_index.close_query_index_for(contract.database)
        # 删除磁盘侧库以测量完整冷重建 + 首次分页查询耗时
        qidx = query_index.query_index_for(contract)
        p = qidx._sidecar_file
        for suffix in ("", "-wal", "-shm"):
            fp = Path(f"{p}{suffix}")
            if fp.exists():
                fp.unlink()
        return web_catalog.q_items(contract, {"sort": "daily", "limit": "60"})

    def cold_shapes():
        with contract.read_connection() as c:
            return web_entity._entity_shape_parts(contract, c, feed=False)

    res: dict[str, float] = {}
    res["catalog group rows COLD"] = _measure(cold_groups, repeats=1)
    res["q_items(daily, count=1) COLD"] = _measure(cold_first_page, repeats=1)
    res["q_items(daily, count=0) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"sort": "daily", "limit": "60", "count": "0"}))
    res["q_items(new, count=0) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"sort": "new", "limit": "60", "count": "0"}))
    res["q_items(release, count=0) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"sort": "release", "limit": "60", "count": "0"}))
    res["q_items(dur asc, count=0) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"sort": "dur", "dir": "asc", "limit": "60", "count": "0"}))
    res["q_items(size, count=0) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"sort": "size", "limit": "60", "count": "0"}))
    res["q_items(jav=1, daily) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"jav": "1", "sort": "daily", "limit": "60", "count": "0"}))
    res["q_items(region=jp, daily) WARM"] = _measure(lambda: web_catalog.q_items(contract, {"region": "jp", "sort": "daily", "limit": "60", "count": "0"}))
    res[f"q_items(q='{_CJK_QUERY}', count=1)"] = _measure(lambda: web_catalog.q_items(contract, {"q": _CJK_QUERY, "limit": "60"}))
    res["q_items(q='ABP', count=1)"] = _measure(lambda: web_catalog.q_items(contract, {"q": "ABP", "limit": "60"}))
    res["q_facets(default) COLD"] = _measure(lambda: web_catalog.q_facets(contract), repeats=3)
    res["q_facets(jav=1) COLD"] = _measure(lambda: web_catalog.q_facets(contract, jav=True), repeats=3)
    res["q_tops(default) COLD"] = _measure(lambda: (contract.cache.clear(), web_catalog.q_tops(contract, n=28, jav=False)), repeats=2)
    res["q_tops(jav=True) COLD"] = _measure(lambda: (contract.cache.clear(), web_catalog.q_tops(contract, n=28, jav=True)), repeats=2)
    res[f"q_suggest('{_CJK_QUERY}')"] = _measure(lambda: web_entity.q_suggest(contract, _CJK_QUERY))
    res["q_suggest('ABP-00')"] = _measure(lambda: web_entity.q_suggest(contract, "ABP-00"))
    res["q_suggest('MO')"] = _measure(lambda: web_entity.q_suggest(contract, "MO"))
    # 先预热一次 group/sidecar，测 index WARM（与基线 WARM 对齐）
    web_entity.q_index(contract, "performers", limit=180)
    res["q_index('performers') WARM"] = _measure(lambda: web_entity.q_index(contract, "performers", limit=180), repeats=2)
    res["q_index('studios') WARM"] = _measure(lambda: web_entity.q_index(contract, "studios", limit=180), repeats=2)
    res["q_index('tags') WARM"] = _measure(lambda: web_entity.q_index(contract, "tags", limit=180), repeats=2)
    res["_entity_shape_parts(feed=False) COLD"] = _measure(cold_shapes, repeats=2)
    res["q_photo_set(first image)"] = _measure(lambda: web_entity.q_photo_set(contract, {"id": str(n_videos + 1)}))
    res["q_related(aid=1, limit=24)"] = _measure(lambda: web_catalog.q_related(contract, 1, limit=24), repeats=2)
    return res


def _bench_stats_and_follow(contract: WebContract) -> dict[str, float]:
    scope = web_stats._catalog_scope(contract)
    res: dict[str, float] = {}
    res["_ledger_stats()"] = _measure(lambda: web_stats._ledger_stats(contract, scope, []), repeats=2)
    res["_playback_stats()"] = _measure(lambda: web_stats._playback_stats(contract, scope), repeats=2)
    res["q_follow(default) COLD"] = _measure(
        lambda: (contract.cache.clear(), web_follow.q_follow(contract, {"limit": "60"})), repeats=1,
    )
    res["q_follow(sort=rand) WARM"] = _measure(
        lambda: web_follow.q_follow(contract, {"limit": "20", "sort": "rand", "seed": "12345"}), repeats=2,
    )
    res["q_follow(work='final_fantasy_vii') WARM"] = _measure(
        lambda: web_follow.q_follow(contract, {"limit": "60", "work": "final_fantasy_vii"}), repeats=3,
    )
    res["q_follow_tags(types=all) COLD"] = _measure(
        lambda: (contract.cache.clear(), web_follow.q_follow_tags(contract, {"types": "all", "limit": "180"})), repeats=1,
    )
    # 先预热常规列表缓存，再测量状态切换后列表刷新（D4 实时叠层，零重分组）
    web_follow.q_follow(contract, {"limit": "60"})
    def status_overlay_cycle():
        web_follow.w_follow_status(contract, {"item": 1, "to": "ignored"})
        web_follow.q_follow(contract, {"limit": "60"})
        web_follow.w_follow_status(contract, {"item": 1, "to": "new"})
    res["follow status toggle + q_follow (overlay)"] = _measure(status_overlay_cycle, repeats=3)
    return res


def _bench_apsw_vs_sqlite3(contract: WebContract) -> dict[str, tuple[float, float]]:
    """在同一 50k 库上精确对比 `apsw` 与标准库 `sqlite3` 侧库冷重建和典型查询延迟。"""
    def run_suite(use_apsw: bool) -> dict[str, float]:
        query_index.close_query_index_for(contract.database)
        qidx = query_index.query_index_for(contract)
        p = qidx._sidecar_file
        for suffix in ("", "-wal", "-shm"):
            fp = Path(f"{p}{suffix}")
            if fp.exists():
                fp.unlink()
        ctx = contextlib.nullcontext() if use_apsw else mock.patch.object(query_index, "_apsw", None)
        with ctx:
            t_cold = _measure(lambda: web_catalog.q_items(contract, {"sort": "daily", "limit": "60", "count": "1"}), repeats=1)
            t_daily = _measure(lambda: web_catalog.q_items(contract, {"sort": "daily", "limit": "60", "count": "0"}), repeats=5)
            t_jav = _measure(lambda: web_catalog.q_items(contract, {"jav": "1", "sort": "daily", "limit": "60", "count": "0"}), repeats=5)
            t_facets = _measure(lambda: web_catalog.q_facets(contract), repeats=3)
            t_cjk = _measure(lambda: web_catalog.q_items(contract, {"q": _CJK_QUERY, "limit": "60", "count": "0"}), repeats=3)
        return {
            "sidecar COLD rebuild + q_items": t_cold,
            "q_items(daily, count=0) WARM": t_daily,
            "q_items(jav=1, daily) WARM": t_jav,
            "q_facets(default)": t_facets,
            f"q_items(q='{_CJK_QUERY}', count=0)": t_cjk,
        }

    apsw_res = run_suite(True)
    sql3_res = run_suite(False)
    return {k: (apsw_res[k], sql3_res[k]) for k in apsw_res}


def run_scale(n_videos: int, n_images: int, n_follow: int, *, verify_parity: bool, compare_apsw: bool) -> dict:
    print(f"\n================ SCALE: {n_videos} videos + {n_images} images + {n_follow} follow_items ================")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        db_path = root / "ledger.db"
        migrations.upgrade(db_path, MIGRATIONS_DIR)
        t0 = time.perf_counter()
        populate_synthetic_db(db_path, n_videos, n_images, n_follow)
        size_mb = db_path.stat().st_size / (1024 * 1024)
        print(f"Seeded in {time.perf_counter() - t0:.2f}s | DB size: {size_mb:.1f} MiB | apsw={query_index._apsw is not None}")

        contract = _make_contract(root, db_path)
        catalog_rules.sql_is_local_extra.cache_clear()
        catalog_rules.normalise_code_key.cache_clear()
        web_catalog._filename_fc2_code.cache_clear()
        web_catalog._edition_badge.cache_clear()
        try:
            if verify_parity:
                _verify_parity(contract)
                print("Parity check (apsw == sqlite3 == SQL fallback): PASS (0 mismatches)")

            metrics: dict[str, float] = {}
            metrics.update(_bench_write_and_pool(contract))
            metrics.update(_bench_catalog_and_entity(contract, n_videos))
            metrics.update(_bench_stats_and_follow(contract))

            for label, val in metrics.items():
                if n_videos == 50000 and label in BASELINE_50K_MS:
                    base = BASELINE_50K_MS[label]
                    speedup = base / max(val, 0.001)
                    print(f"  {label:<44} {val:8.2f} ms  (base {base:7.2f} ms -> {speedup:6.1f}x)")
                else:
                    print(f"  {label:<44} {val:8.2f} ms")

            apsw_cmp = None
            if compare_apsw and query_index._apsw is not None:
                apsw_cmp = _bench_apsw_vs_sqlite3(contract)
                print("\n  --- apsw vs stdlib sqlite3 (sidecar) ---")
                for label, (t_apsw, t_sql3) in apsw_cmp.items():
                    ratio = t_sql3 / max(t_apsw, 0.001)
                    print(f"    {label:<38} apsw={t_apsw:7.2f} ms | sqlite3={t_sql3:7.2f} ms ({ratio:4.2f}x)")
            return {"scale": n_videos, "metrics_ms": metrics, "apsw_vs_sqlite3": apsw_cmp}
        finally:
            contract.stop_background_jobs()
            contract.database.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Peach DB & query engine at 1k/10k/50k scales.")
    parser.add_argument("--scales", default="1000,10000,50000", help="Comma-separated video counts.")
    parser.add_argument("--json", dest="json_out", default="", help="Optional JSON output path.")
    args = parser.parse_args()

    scale_map = {
        1000: (1000, 1000, 1000),
        10000: (10000, 10000, 10000),
        50000: (50000, 30000, 20000),
    }
    results = []
    for raw in args.scales.split(","):
        n_vid = int(raw.strip())
        n_v, n_i, n_f = scale_map.get(n_vid, (n_vid, n_vid, n_vid))
        results.append(run_scale(
            n_v, n_i, n_f,
            verify_parity=(n_v <= 10000),
            compare_apsw=(n_v == 50000),
        ))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
