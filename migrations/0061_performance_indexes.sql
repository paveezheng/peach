-- 性能索引与 FTS5 rowid 对齐（不改任何既有表结构与历史迁移）。
--
-- 1. 复合与部分覆盖索引：
--    - `asset_entity(entity_id, role, asset_id)` 覆盖实体计数、相关推荐与按角色反查作品；
--    - `asset` 活跃视频排序/番号部分索引消除名称/发行日/时长排序和番号精确查的全表扫描与临时排序；
--    - `task_run` 活跃状态、完成时间与父子状态索引消除 `/api/result-updates` 与 `/api/tasks` 的扫表；
--    - `download_task` 后处理状态索引与 `asset_tag(tag, asset_id)` 覆盖索引消除热路径回表。
-- 2. FTS5 `asset_search` rowid 对齐：
--    `asset_id` 是 UNINDEXED 列，原触发器 `DELETE FROM asset_search WHERE asset_id=...`
--    每次删除或更新都全表扫描整张 FTS 虚表。将每行以 `rowid = asset_id` 重建并改用
--    `WHERE rowid = ...` / `WHERE rowid IN (...)`，删除退回 O(1) 主键定位，保留 `asset_id` 列不变。

CREATE INDEX IF NOT EXISTS idx_asset_entity_entity_role_asset
  ON asset_entity(entity_id, role, asset_id);

CREATE INDEX IF NOT EXISTS idx_asset_active_video_name
  ON asset(name COLLATE NOCASE, id)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_release
  ON asset(release_date DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_duration
  ON asset(duration DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_code
  ON asset(code COLLATE NOCASE)
  WHERE medium='video' AND disposal IS NULL AND code IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_task_run_active_status
  ON task_run(status, task_key, id DESC)
  WHERE status IN ('pending', 'running');

CREATE INDEX IF NOT EXISTS idx_task_run_finished_top
  ON task_run(finished_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_task_run_parent_status
  ON task_run(parent_run_id, status)
  WHERE parent_run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_download_task_postprocess_asset
  ON download_task(postprocess_state, asset_id)
  WHERE asset_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_asset_tag_tag_asset
  ON asset_tag(tag, asset_id);

DROP TRIGGER IF EXISTS asset_search_asset_insert;
DROP TRIGGER IF EXISTS asset_search_asset_update;
DROP TRIGGER IF EXISTS asset_search_asset_delete;
DROP TRIGGER IF EXISTS asset_search_relation_insert;
DROP TRIGGER IF EXISTS asset_search_relation_delete;
DROP TRIGGER IF EXISTS asset_search_relation_update;
DROP TRIGGER IF EXISTS asset_search_entity_update;
DROP TRIGGER IF EXISTS asset_search_alias_insert;
DROP TRIGGER IF EXISTS asset_search_alias_delete;
DROP TRIGGER IF EXISTS asset_search_alias_update;
DROP TRIGGER IF EXISTS asset_search_term_insert;
DROP TRIGGER IF EXISTS asset_search_term_delete;
DROP TRIGGER IF EXISTS asset_search_term_update;

DELETE FROM asset_search;
INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
SELECT asset_id,asset_id,name,code,entities,search_terms FROM asset_search_source;

CREATE TRIGGER asset_search_asset_insert AFTER INSERT ON asset BEGIN
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.id;
END;

CREATE TRIGGER asset_search_asset_update
AFTER UPDATE OF name,code,catalog_title,original_title ON asset BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.id;
END;

CREATE TRIGGER asset_search_asset_delete AFTER DELETE ON asset BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.id;
END;

CREATE TRIGGER asset_search_relation_insert AFTER INSERT ON asset_entity BEGIN
  DELETE FROM asset_search WHERE rowid=NEW.asset_id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.asset_id;
END;

CREATE TRIGGER asset_search_relation_delete AFTER DELETE ON asset_entity BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.asset_id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=OLD.asset_id;
END;

CREATE TRIGGER asset_search_relation_update
AFTER UPDATE OF asset_id,entity_id ON asset_entity BEGIN
  DELETE FROM asset_search WHERE rowid IN (OLD.asset_id,NEW.asset_id);
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id IN (OLD.asset_id,NEW.asset_id);
END;

CREATE TRIGGER asset_search_entity_update
AFTER UPDATE OF canonical_name ON entity BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.id);
END;

CREATE TRIGGER asset_search_alias_insert AFTER INSERT ON entity_alias BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id);
END;

CREATE TRIGGER asset_search_alias_delete AFTER DELETE ON entity_alias BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id);
END;

CREATE TRIGGER asset_search_alias_update
AFTER UPDATE OF alias,entity_id ON entity_alias BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id)
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (
    SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id)
  );
END;

CREATE TRIGGER asset_search_term_insert AFTER INSERT ON entity_search_term BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id);
END;

CREATE TRIGGER asset_search_term_delete AFTER DELETE ON entity_search_term BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id);
END;

CREATE TRIGGER asset_search_term_update
AFTER UPDATE OF term,entity_id ON entity_search_term BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id)
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (
    SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id)
  );
END;
