-- 性能优化索引、关注编目修订分离与 FTS5 事务内合并刷新（不改既有真相表结构与历史迁移）。
--
-- 1. 移除严格被 0061 复合覆盖索引前缀覆盖的两条冗余索引，减少写入放大：
--    - `idx_asset_entity_entity_role` 被 `idx_asset_entity_entity_role_asset(entity_id, role, asset_id)` 覆盖；
--    - `idx_asset_tag_tag` 被 `idx_asset_tag_tag_asset(tag, asset_id)` 覆盖。
-- 2. 补充活跃视频确定性排序部分索引（体积、播放次数、评分、高潮次数、最近播放、入库时间）。
-- 3. `follow_item_catalog` 修订号（比照 0058 的 `asset_catalog`）：
--    仅状态切换（`status`）、媒体隐藏（`hidden_media_json`）、复扫时间戳（`last_seen_at`）
--    与纯图片宽高补全（事务内 `follow_dims_only` 标记）不推高编目分组版本，避免整库关注缓存雪崩。
-- 4. `fts_dirty` 与 `ledger_trigger_state`：
--    外部直连 `sqlite3.connect` 默认保持立即同步 FTS5（与 0061 完全一致）；
--    `LedgerDatabase.write_transaction()` 在持写锁的事务内开启 `defer_fts`，将单条资产的多次
--    `asset_entity` 关联触发器合并为提交前一次性 `asset_search` 刷新，消除 O(K^2) FTS5 写放大。

DROP INDEX IF EXISTS idx_asset_entity_entity_role;
DROP INDEX IF EXISTS idx_asset_tag_tag;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_size
  ON asset(size DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_plays
  ON asset(play_count DESC, last_played DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_rating
  ON asset(rating DESC, o_count DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_o
  ON asset(o_count DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_played
  ON asset(last_played DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL AND last_played IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_asset_active_video_first_seen
  ON asset(first_seen DESC, id DESC)
  WHERE medium='video' AND disposal IS NULL;

CREATE TABLE IF NOT EXISTS ledger_trigger_state(
  key TEXT PRIMARY KEY
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS fts_dirty(
  asset_id INTEGER PRIMARY KEY
);

INSERT OR IGNORE INTO ledger_revision(tbl, n) VALUES('follow_item_catalog', 0);

DROP TRIGGER IF EXISTS rev_follow_item_catalog_insert;
DROP TRIGGER IF EXISTS rev_follow_item_catalog_delete;
DROP TRIGGER IF EXISTS rev_follow_item_catalog_update;

CREATE TRIGGER rev_follow_item_catalog_insert AFTER INSERT ON follow_item BEGIN
  UPDATE ledger_revision SET n=n+1 WHERE tbl='follow_item_catalog';
END;

CREATE TRIGGER rev_follow_item_catalog_delete AFTER DELETE ON follow_item BEGIN
  UPDATE ledger_revision SET n=n+1 WHERE tbl='follow_item_catalog';
END;

CREATE TRIGGER rev_follow_item_catalog_update AFTER UPDATE OF
  id, source_id, external_id, title, url, media_url, thumb_url, published_at,
  published_precision, version, duration, release_key, variant_kind, variant_label,
  group_hint, asset_id, evidence_path, metadata_json, first_seen_at
ON follow_item
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='follow_dims_only')
BEGIN
  UPDATE ledger_revision SET n=n+1 WHERE tbl='follow_item_catalog';
END;

-- 重建 12 组 FTS5 触发器：默认立即同步，事务内开启 defer_fts 时合并写入 fts_dirty。
DROP TRIGGER IF EXISTS asset_search_asset_insert;
DROP TRIGGER IF EXISTS asset_search_asset_insert_defer;
DROP TRIGGER IF EXISTS asset_search_asset_update;
DROP TRIGGER IF EXISTS asset_search_asset_update_defer;
DROP TRIGGER IF EXISTS asset_search_asset_delete;
DROP TRIGGER IF EXISTS asset_search_relation_insert;
DROP TRIGGER IF EXISTS asset_search_relation_insert_defer;
DROP TRIGGER IF EXISTS asset_search_relation_delete;
DROP TRIGGER IF EXISTS asset_search_relation_delete_defer;
DROP TRIGGER IF EXISTS asset_search_relation_update;
DROP TRIGGER IF EXISTS asset_search_relation_update_defer;
DROP TRIGGER IF EXISTS asset_search_entity_update;
DROP TRIGGER IF EXISTS asset_search_entity_update_defer;
DROP TRIGGER IF EXISTS asset_search_alias_insert;
DROP TRIGGER IF EXISTS asset_search_alias_insert_defer;
DROP TRIGGER IF EXISTS asset_search_alias_delete;
DROP TRIGGER IF EXISTS asset_search_alias_delete_defer;
DROP TRIGGER IF EXISTS asset_search_alias_update;
DROP TRIGGER IF EXISTS asset_search_alias_update_defer;
DROP TRIGGER IF EXISTS asset_search_term_insert;
DROP TRIGGER IF EXISTS asset_search_term_insert_defer;
DROP TRIGGER IF EXISTS asset_search_term_delete;
DROP TRIGGER IF EXISTS asset_search_term_delete_defer;
DROP TRIGGER IF EXISTS asset_search_term_update;
DROP TRIGGER IF EXISTS asset_search_term_update_defer;

CREATE TRIGGER asset_search_asset_insert AFTER INSERT ON asset
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.id;
END;

CREATE TRIGGER asset_search_asset_insert_defer AFTER INSERT ON asset
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(NEW.id);
END;

CREATE TRIGGER asset_search_asset_update
AFTER UPDATE OF name,code,catalog_title,original_title ON asset
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.id;
END;

CREATE TRIGGER asset_search_asset_update_defer
AFTER UPDATE OF name,code,catalog_title,original_title ON asset
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(NEW.id);
END;

CREATE TRIGGER asset_search_asset_delete AFTER DELETE ON asset BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.id;
  DELETE FROM fts_dirty WHERE asset_id=OLD.id;
END;

CREATE TRIGGER asset_search_relation_insert AFTER INSERT ON asset_entity
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid=NEW.asset_id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=NEW.asset_id;
END;

CREATE TRIGGER asset_search_relation_insert_defer AFTER INSERT ON asset_entity
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(NEW.asset_id);
END;

CREATE TRIGGER asset_search_relation_delete AFTER DELETE ON asset_entity
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid=OLD.asset_id;
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id=OLD.asset_id;
END;

CREATE TRIGGER asset_search_relation_delete_defer AFTER DELETE ON asset_entity
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(OLD.asset_id);
END;

CREATE TRIGGER asset_search_relation_update
AFTER UPDATE OF asset_id,entity_id ON asset_entity
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (OLD.asset_id,NEW.asset_id);
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source WHERE asset_id IN (OLD.asset_id,NEW.asset_id);
END;

CREATE TRIGGER asset_search_relation_update_defer
AFTER UPDATE OF asset_id,entity_id ON asset_entity
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(OLD.asset_id);
  INSERT OR IGNORE INTO fts_dirty(asset_id) VALUES(NEW.asset_id);
END;

CREATE TRIGGER asset_search_entity_update
AFTER UPDATE OF canonical_name ON entity
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.id);
END;

CREATE TRIGGER asset_search_entity_update_defer
AFTER UPDATE OF canonical_name ON entity
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id=NEW.id;
END;

CREATE TRIGGER asset_search_alias_insert AFTER INSERT ON entity_alias
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id);
END;

CREATE TRIGGER asset_search_alias_insert_defer AFTER INSERT ON entity_alias
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id;
END;

CREATE TRIGGER asset_search_alias_delete AFTER DELETE ON entity_alias
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id);
END;

CREATE TRIGGER asset_search_alias_delete_defer AFTER DELETE ON entity_alias
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id;
END;

CREATE TRIGGER asset_search_alias_update
AFTER UPDATE OF alias,entity_id ON entity_alias
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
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

CREATE TRIGGER asset_search_alias_update_defer
AFTER UPDATE OF alias,entity_id ON entity_alias
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id);
END;

CREATE TRIGGER asset_search_term_insert AFTER INSERT ON entity_search_term
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id);
END;

CREATE TRIGGER asset_search_term_insert_defer AFTER INSERT ON entity_search_term
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id=NEW.entity_id;
END;

CREATE TRIGGER asset_search_term_delete AFTER DELETE ON entity_search_term
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  DELETE FROM asset_search WHERE rowid IN (
    SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id
  );
  INSERT INTO asset_search(rowid,asset_id,name,code,entities,search_terms)
  SELECT asset_id,asset_id,name,code,entities,search_terms
  FROM asset_search_source
  WHERE asset_id IN (SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id);
END;

CREATE TRIGGER asset_search_term_delete_defer AFTER DELETE ON entity_search_term
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id=OLD.entity_id;
END;

CREATE TRIGGER asset_search_term_update
AFTER UPDATE OF term,entity_id ON entity_search_term
WHEN NOT EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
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

CREATE TRIGGER asset_search_term_update_defer
AFTER UPDATE OF term,entity_id ON entity_search_term
WHEN EXISTS (SELECT 1 FROM ledger_trigger_state WHERE key='defer_fts')
BEGIN
  INSERT OR IGNORE INTO fts_dirty(asset_id)
  SELECT asset_id FROM asset_entity WHERE entity_id IN (OLD.entity_id,NEW.entity_id);
END;
